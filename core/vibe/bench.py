# -*- coding: utf-8 -*-
"""lane53 R-173 TASK-BENCH (issue #202, WAVE-9 §9.4) — bench 20 file-based задач локально, без деструктивных действий.

Набор задач: data/bench/tasks.json (в git, versioned). Раннер: этот модуль.

Запуск (команда/руками):
- `python -m core.vibe.bench`            — read-only dry-run (валидация tasks.json + план; без worktree);
- `python -m core.vibe.bench --run`      — полный прогон (локально mutating: временные git worktree; no network;
  без записи в репо — `git status --porcelain` сверяется до/после, worktree временный и удаляется в finally);
- `python -m core.vibe.bench --tasks PATH [--run]`.

REST-поверхности у bench нет, поэтому origin-guard/confirmation-token (SEC-01) не применяются; класс WRITE в journal
не используется — state/journal vibe-цикла пишутся во временную dir вне репо и удаляются вместе с worktree.

Per-task: git worktree HEAD (паттерн selfcheck R-092) → vibe pipeline R-111 (VibeLoop) → router только local
(no-cloud, force_local_route) → патч применяется внутри worktree worker'ом
(`python -m core.vibe.selfcheck --worker <wt> <patch.json>`, cwd=worktree — patch_engine резолвится от worktree)
→ self-check verdict в worktree (targeted pytest в песочнице + expect files/contains из tasks.json) → cleanup в finally.

Fail-closed: fallback/таймаут модели → задача fail, bench идёт дальше; unsafe target (abs/..\\) → fail до apply;
worktree leak → cleanup в finally; невалидный tasks.json → bench не стартует (invalid_tasks).

Метрики OBS-01 (R-143): bench.task.* (per-task run/pass/fail + duration), bench.runs/passed/failed,
gauge bench.success_rate; алерт bench.alert (critical) при success_rate < threshold (0.9).

Без persistent state в репо: отчёт — in-memory + stdout CLI. Модуль stdlib-only на import (vibe loop/selfcheck/obs — lazy).
"""
import json
import os
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TASKS_SCHEMA_VERSION = 1
TASKS_OWNER = 'core/vibe/bench'
TASKS_REL = os.path.join('data', 'bench', 'tasks.json')
SUCCESS_THRESHOLD_DEFAULT = 0.9
EXPECTED_TASKS = 20

TASK_KINDS = ('create_file', 'edit_file', 'refactor_file', 'refactor_module', 'readme',
              'add_test', 'docs', 'rename', 'config', 'cleanup')

# R-143: правило алерта для core/alerts (gauge bench.success_rate < 0.9) — плюс emit bench.alert в run_bench.
BENCH_ALERT_RULE = {'name': 'bench-success-rate', 'metric': 'bench.success_rate', 'op': 'lt',
                    'threshold': SUCCESS_THRESHOLD_DEFAULT, 'severity': 'critical', 'enabled': True}

DEFAULT_TASK_TIMEOUT_SEC = 600.0
DEFAULT_APPLY_TIMEOUT_SEC = 120.0
MAX_ITERATIONS_DEFAULT = 2

_FALLBACK_LOCAL_PROVIDERS = {'ollama', 'lmstudio', 'llamacpp', 'bionic', 'strata'}


def _obs():
    from core import obs
    return obs


def tasks_path(base_dir=None):
    return os.path.join(base_dir or BASE, TASKS_REL)


def _safe_rel(rel):
    """Fail-closed проверка относительного пути: без abs/backslash/drive/'..'/пустых сегментов."""
    if not isinstance(rel, str) or not rel:
        return False
    if rel.startswith('/') or rel.startswith('\\') or '\\' in rel:
        return False
    if len(rel) >= 2 and rel[1] == ':':
        return False
    if chr(0) in rel:
        return False
    if any(p in ('', '.', '..') for p in rel.split('/')):
        return False
    return True


def validate_task(task, index=0):
    """-> error str | None."""
    if not isinstance(task, dict):
        return 'task[%d] is not an object' % index
    tid = task.get('id')
    if not isinstance(tid, str) or not tid or not all(c.isalnum() or c in '_-' for c in tid):
        return 'task[%d] bad id: %r' % (index, tid)
    if task.get('kind') not in TASK_KINDS:
        return 'task %s bad kind: %r (allowed: %s)' % (tid, task.get('kind'), TASK_KINDS)
    prompt = task.get('prompt')
    if not isinstance(prompt, str) or len(prompt.strip()) < 10:
        return 'task %s bad prompt' % tid
    expect = task.get('expect') or {}
    if not isinstance(expect, dict):
        return 'task %s bad expect' % tid
    files = expect.get('files') or []
    if not isinstance(files, list) or not all(_safe_rel(f) for f in files):
        return 'task %s bad expect.files' % tid
    contains = expect.get('contains') or {}
    if not isinstance(contains, dict):
        return 'task %s bad expect.contains' % tid
    for f, markers in contains.items():
        if not _safe_rel(f) or not isinstance(markers, list) or not all(isinstance(m, str) and m for m in markers):
            return 'task %s bad expect.contains[%r]' % (tid, f)
    return None


def load_tasks(base_dir=None, path=None):
    """-> (spec, error). spec = {'threshold': float, 'tasks': [...]}; fail-closed на unknown schema/структуру."""
    path = path or tasks_path(base_dir)
    try:
        with open(path, 'r', encoding='utf-8') as f:
            doc = json.load(f)
    except OSError as e:
        return None, 'MISSING/UNREADABLE: %s: %s' % (path, e)
    except ValueError as e:
        return None, 'CORRUPT json: %s: %s' % (path, e)
    if not isinstance(doc, dict):
        return None, 'CORRUPT: root is not an object'
    if doc.get('owner') != TASKS_OWNER:
        return None, 'BAD_OWNER: %r (expected %r)' % (doc.get('owner'), TASKS_OWNER)
    if doc.get('schema_version') != TASKS_SCHEMA_VERSION:
        return None, 'UNKNOWN_SCHEMA: %r (expected %s) — fail-closed, no downgrade' % (
            doc.get('schema_version'), TASKS_SCHEMA_VERSION)
    tasks = doc.get('tasks')
    if not isinstance(tasks, list) or not tasks:
        return None, 'CORRUPT: tasks must be a non-empty list'
    seen = set()
    for i, t in enumerate(tasks):
        err = validate_task(t, i)
        if err:
            return None, err
        if t['id'] in seen:
            return None, 'duplicate task id: %s' % t['id']
        seen.add(t['id'])
    try:
        threshold = float(doc.get('threshold') or SUCCESS_THRESHOLD_DEFAULT)
    except (TypeError, ValueError):
        threshold = SUCCESS_THRESHOLD_DEFAULT
    if not 0.0 < threshold <= 1.0:
        return None, 'CORRUPT: threshold out of range: %r' % doc.get('threshold')
    return {'threshold': threshold, 'tasks': tasks}, None


def repo_dirty_count(base_dir=None):
    """git status --porcelain в base_dir -> int | None (None — нет git/не репо). Read-only."""
    base = base_dir or BASE
    try:
        r = subprocess.run(['git', '-C', base, 'status', '--porcelain'],
                           capture_output=True, text=True, timeout=30)
    except Exception:
        return None
    if r.returncode != 0:
        return None
    return len([ln for ln in (r.stdout or '').splitlines() if ln.strip()])


def force_local_route(route):
    """no-cloud: route с cloud-провайдером принудительно заменяется на local (fail-closed к local)."""
    route = route if isinstance(route, dict) else {}
    provider = str(route.get('provider') or '')
    try:
        from core.router.matrix import LOCAL_PROVIDERS
        local = set(LOCAL_PROVIDERS)
    except Exception:
        local = set(_FALLBACK_LOCAL_PROVIDERS)
    if provider in local:
        out = dict(route)
        out['reason'] = '%s | bench no-cloud (local only)' % (out.get('reason') or 'local')
        return out
    return {'model': None, 'provider': 'ollama',
            'reason': 'bench no-cloud: forced local (router suggested provider=%r)' % (provider or None)}


def _default_router(task):
    route = None
    try:
        from core.router.matrix import lookup
        r = lookup(task)
        if isinstance(r, dict) and (r.get('model') or r.get('provider')):
            route = {'model': r.get('model'), 'provider': r.get('provider'),
                     'reason': str(r.get('reason') or 'router matrix')}
    except Exception:
        route = None
    return force_local_route(route or {'model': None, 'provider': None, 'reason': 'default local-first'})


def _default_preview(patch):
    import patch_engine
    return patch_engine.preview_patch(patch)


def _default_pipeline_self_check(patch):
    """Лёгкий read-only self-check на этапе pipeline (preview + safe targets); тяжёлый verdict — в worktree."""
    reasons = []
    try:
        import patch_engine
        prev = patch_engine.preview_patch(patch)
        if not (isinstance(prev, dict) and prev.get('success')):
            reasons.append('preview failed: %s' % str((prev or {}).get('error') or 'unknown')[:200])
    except Exception as e:
        reasons.append('preview error (fail-closed): %s: %s' % (type(e).__name__, str(e)[:150]))
    for op in (patch or {}).get('operations') or []:
        t = str(op.get('target_file') or '')
        if not _safe_rel(t):
            reasons.append('unsafe target refused: %s' % t[:100])
    ok = not reasons
    return {'success': ok, 'verdict': 'pass' if ok else 'fail', 'reasons': reasons}


class TaskBench:
    """R-173 раннер: per-task изолированный git worktree + vibe pipeline (local-only) + self-check verdict."""

    def __init__(self, base_dir=None, llm=None, router=None, skills=None,
                 worktree_factory=None, cleanup=None, launcher=None,
                 apply_worker=None, tests_runner=None, preview=None, pipeline_self_check=None,
                 max_iterations=MAX_ITERATIONS_DEFAULT, task_timeout_sec=DEFAULT_TASK_TIMEOUT_SEC):
        self.base_dir = os.path.abspath(base_dir or BASE)
        self._llm = llm
        self._router = router
        self._skills = skills
        self._worktree_factory = worktree_factory
        self._cleanup = cleanup
        self._launcher = launcher
        self._apply_worker = apply_worker
        self._tests_runner = tests_runner
        self._preview = preview
        self._pipeline_self_check = pipeline_self_check
        self.max_iterations = max(1, int(max_iterations))
        self.task_timeout_sec = float(task_timeout_sec)

    # ------------------------------------------------------------- defaults (lazy)

    def _wt_factory(self):
        if self._worktree_factory is not None:
            return self._worktree_factory
        from core.vibe import selfcheck
        return selfcheck._default_worktree_factory

    def _wt_cleanup(self):
        if self._cleanup is not None:
            return self._cleanup
        from core.vibe import selfcheck
        return selfcheck._default_cleanup

    def _apply_in_worktree(self, wt, patch_path, timeout):
        if self._apply_worker is not None:
            return self._apply_worker(wt, patch_path, timeout)
        from core.vibe import selfcheck
        return selfcheck._run_worker_apply(wt, patch_path, timeout=timeout, launcher=self._launcher)

    def _run_tests_in_worktree(self, wt, test_files, timeout):
        if self._tests_runner is not None:
            return self._tests_runner(wt, test_files, timeout)
        from core.vibe import selfcheck
        return selfcheck._run_tests(wt, test_files or ['tests'], timeout, launcher=self._launcher)

    def _make_loop(self, state_dir):
        from core.vibe.loop import VibeLoop
        router = self._router or _default_router
        preview = self._preview or _default_preview
        self_check = self._pipeline_self_check or _default_pipeline_self_check
        return VibeLoop(llm=self._llm, router=lambda task: force_local_route(router(task)),
                        skills=self._skills, preview=preview, self_check=self_check,
                        base_dir=state_dir, max_iterations=self.max_iterations)

    # ------------------------------------------------------------- per-task run

    def run_task(self, task):
        """-> {'id','kind','verdict','success','reasons','checks','duration_ms','run_id','route'}"""
        tid = str(task.get('id') or '')
        result = {'id': tid, 'kind': task.get('kind'), 'verdict': 'fail', 'success': False,
                  'reasons': [], 'checks': {}, 'duration_ms': 0, 'run_id': '', 'route': {}}
        t0 = time.perf_counter()
        wt = tmp = None
        try:
            wt, tmp = self._wt_factory()(self.base_dir)
            state_dir = os.path.join(tmp, 'vibe-state')
            os.makedirs(state_dir, exist_ok=True)
            loop = self._make_loop(state_dir)
            try:
                res = loop.run(str(task.get('prompt') or ''), mode='single', apply=False,
                               max_iterations=self.max_iterations)
            except Exception as e:
                res = {'success': False, 'error': '%s: %s' % (type(e).__name__, str(e)[:200])}
            run = res.get('run') or {}
            result['run_id'] = str(run.get('run_id') or '')
            result['route'] = dict(run.get('route') or {})
            if not res.get('success'):
                result['reasons'].append('pipeline failed: %s' % str(
                    res.get('error') or run.get('error') or res.get('code') or 'unknown')[:300])
            else:
                patch = run.get('patch') or {}
                targets = [str(op.get('target_file') or '') for op in patch.get('operations') or []]
                result['checks']['targets'] = targets
                unsafe = [t for t in targets if not _safe_rel(t)]
                if unsafe:
                    result['reasons'].append('unsafe target refused (fail-closed): %s' % ', '.join(unsafe)[:200])
                else:
                    patch_path = os.path.join(tmp, 'patch.json')
                    with open(patch_path, 'w', encoding='utf-8') as f:
                        json.dump(patch, f, ensure_ascii=False)
                    rc = self._apply_in_worktree(
                        wt, patch_path, timeout=min(DEFAULT_APPLY_TIMEOUT_SEC, self.task_timeout_sec))
                    result['checks']['apply_rc'] = rc
                    if rc != 0:
                        result['reasons'].append('apply in worktree failed (rc=%s)' % rc)
                    else:
                        self._verify_worktree(task, wt, targets, result)
            verdict = 'pass' if not result['reasons'] else 'fail'
            result['verdict'] = verdict
            result['success'] = verdict == 'pass'
        except Exception as e:
            result['verdict'] = 'fail'
            result['success'] = False
            result['reasons'].append('bench error (fail-closed): %s: %s' % (type(e).__name__, str(e)[:200]))
        finally:
            if wt and tmp:
                try:
                    self._wt_cleanup()(wt, tmp, self.base_dir)
                except Exception:
                    pass
            result['duration_ms'] = int((time.perf_counter() - t0) * 1000)
            self._emit_task_metrics(result)
        return result

    def _verify_worktree(self, task, wt, targets, result):
        """Self-check verdict в worktree: targeted pytest (если .py targets) + expect files/contains."""
        from core.vibe import selfcheck as _sc
        if _sc._is_python(targets):
            test_files = _sc._target_tests(targets, os.path.join(wt, 'tests'))
            rc = self._run_tests_in_worktree(wt, test_files, timeout=self.task_timeout_sec)
            result['checks']['tests_rc'] = rc
            result['checks']['tests'] = test_files
            if rc != 0:
                result['reasons'].append('pytest in worktree failed (rc=%s)' % rc)
        expect = task.get('expect') or {}
        for f in expect.get('files') or []:
            if not os.path.isfile(os.path.join(wt, f)):
                result['reasons'].append('expect missing file: %s' % f)
        for f, markers in (expect.get('contains') or {}).items():
            p = os.path.join(wt, f)
            if not os.path.isfile(p):
                result['reasons'].append('expect missing file (contains): %s' % f)
                continue
            try:
                with open(p, 'r', encoding='utf-8', errors='replace') as fh:
                    content = fh.read()
            except OSError as e:
                result['reasons'].append('expect unreadable %s: %s' % (f, e))
                continue
            for m in markers:
                if m not in content:
                    result['reasons'].append('expect marker %r not found in %s' % (m, f))

    def _emit_task_metrics(self, result):
        try:
            obs = _obs()
            tid = str(result.get('id') or '')
            verdict = str(result.get('verdict') or 'fail')
            obs.inc('bench.task.run', task_id=tid)
            obs.inc('bench.task.%s' % verdict, task_id=tid)
            obs.gauge('bench.task.%s.duration_ms' % tid, int(result.get('duration_ms') or 0))
            obs.emit('bench.task', 'task %s (%s) verdict=%s' % (tid, result.get('kind'), verdict),
                     level='info' if verdict == 'pass' else 'warning',
                     task_id=tid, task_kind=result.get('kind'), verdict=verdict,
                     reasons=result.get('reasons') or [])
        except Exception:
            pass

    # ------------------------------------------------------------- whole bench

    def run_bench(self, tasks=None, threshold=None):
        """-> отчёт {'success','ok','total','passed','failed','success_rate','threshold','tasks','repo_writes_outside_worktree',...}"""
        t0 = time.perf_counter()
        if tasks is None:
            spec, err = load_tasks(self.base_dir)
            if err:
                return {'success': False, 'code': 'invalid_tasks', 'error': err, 'dry_run': False,
                        'total': 0, 'passed': 0, 'failed': 0, 'success_rate': 0.0,
                        'threshold': threshold or SUCCESS_THRESHOLD_DEFAULT, 'tasks': [],
                        'repo_writes_outside_worktree': None, 'duration_ms': 0}
            tasks = spec['tasks']
            if threshold is None:
                threshold = spec['threshold']
        threshold = SUCCESS_THRESHOLD_DEFAULT if threshold is None else float(threshold)
        before = repo_dirty_count(self.base_dir)
        results = [self.run_task(t) for t in tasks]
        after = repo_dirty_count(self.base_dir)
        outside = None if (before is None or after is None) else max(0, after - before)
        total = len(results)
        passed = len([r for r in results if r.get('verdict') == 'pass'])
        failed = total - passed
        rate = (passed / total) if total else 0.0
        duration_ms = int((time.perf_counter() - t0) * 1000)
        ok = rate >= threshold
        try:
            obs = _obs()
            obs.inc('bench.runs')
            obs.inc('bench.passed', passed)
            obs.inc('bench.failed', failed)
            obs.gauge('bench.success_rate', round(rate, 4))
            obs.gauge('bench.last_duration_ms', duration_ms)
            obs.emit('bench.run',
                     'bench: %d/%d passed, success_rate=%.4f (threshold=%.2f)' % (passed, total, rate, threshold),
                     level='info' if ok else 'warning', success_rate=round(rate, 4),
                     passed=passed, failed=failed, threshold=threshold)
            if not ok:
                obs.inc('bench.alerts')
                obs.emit('bench.alert', 'bench success_rate %.4f < %.2f' % (rate, threshold), level='critical',
                         success_rate=round(rate, 4), threshold=threshold)
        except Exception:
            pass
        return {'success': True, 'ok': ok, 'dry_run': False, 'total': total, 'passed': passed,
                'failed': failed, 'success_rate': round(rate, 4), 'threshold': threshold,
                'tasks': results, 'repo_writes_outside_worktree': outside, 'duration_ms': duration_ms}


def dry_run(base_dir=None, path=None):
    """Read-only: валидация tasks.json + план. Без worktree, без записи."""
    spec, err = load_tasks(base_dir, path)
    if err:
        return {'success': False, 'dry_run': True, 'error': err, 'count': 0, 'tasks': [],
                'threshold': SUCCESS_THRESHOLD_DEFAULT}
    tasks = spec['tasks']
    return {'success': True, 'dry_run': True, 'count': len(tasks), 'expected': EXPECTED_TASKS,
            'threshold': spec['threshold'],
            'tasks': [{'id': t['id'], 'kind': t['kind']} for t in tasks],
            'note': 'read-only dry-run; --run: временные git worktree per task (no network, без записи в репо)'}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    run_mode = '--run' in argv
    path = None
    if '--tasks' in argv:
        i = argv.index('--tasks')
        path = argv[i + 1] if i + 1 < len(argv) else None
    if not run_mode:
        rep = dry_run(BASE, path)
        print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))
        return 0 if rep.get('success') else 2
    if path:
        spec, err = load_tasks(BASE, path)
        if err:
            print(json.dumps({'success': False, 'code': 'invalid_tasks', 'error': err},
                             ensure_ascii=False, indent=2))
            return 2
        bench = TaskBench(base_dir=BASE)
        rep = bench.run_bench(tasks=spec['tasks'], threshold=spec['threshold'])
    else:
        bench = TaskBench(base_dir=BASE)
        rep = bench.run_bench()
    print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))
    return 0 if rep.get('ok') else 1


if __name__ == '__main__':
    sys.exit(main())
