"""lane26 R-092 (VB-03) — vibe-loop self-check: патч → тесты в изолированной песочнице → verdict.

Цикл: preview (read-only) → git worktree-копия HEAD → применение патча в копии →
прогон целевых pytest (+ typecheck/build если фронт) в песочнице (core/sandbox, no network) →
verdict pass/fail с причинами. При pass патч уходит в PATCHMASTER как обычный (с confirm),
при fail — только в журнал vibe. Fail-closed: self-check не запущен/упал → патч НЕ применяется.

Лимиты: max_duration_sec (по умолчанию 600), max_iterations (heal-цикл сверху), запрет на CRITICAL-файлы
(через sandbox policy read-only). Метрики R-094: obs vibe.selfcheck.*.

Инъекции для тестов: worktree_factory / runner / launcher. Модуль stdlib-only на import
(patch_engine/sandbox/obs — lazy внутри методов).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

DEFAULT_MAX_DURATION_SEC = 600.0
DEFAULT_TEST_TIMEOUT_SEC = 300.0
DEFAULT_TYPECHECK_TIMEOUT_SEC = 180.0
WORKER_FLAG = '--worker'

_lock = threading.RLock()
_last_verdict = None


def _obs():
    from core import obs
    return obs


def _targets(patch):
    return [str(op.get('target_file') or '') for op in (patch or {}).get('operations') or []]


def _is_frontend(targets):
    return any(t.startswith('src/') or t.startswith('docs/') or 'package' in os.path.basename(t)
               for t in targets if t)


def _is_python(targets):
    return any(t.endswith('.py') for t in targets if t)


def _target_tests(targets, tests_dir):
    """Эвристика: целевые тесты по изменённым файлам (test_<имя>.py и test_<dir>_<имя>.py) + smoke vibe/sandbox."""
    import glob
    import re
    chosen = set()
    for t in targets:
        t = str(t).replace('\\', '/')
        base = os.path.basename(t)
        if not base.endswith('.py') or base == '__init__.py':
            continue
        stem = re.sub(r'\.py$', '', base)
        rel = re.sub(r'\.py$', '', t)
        parts = [p for p in rel.split('/') if p]
        cands = {'test_%s.py' % stem, 'test_%s_*.py' % stem}
        if len(parts) > 1:
            cands.add('test_%s.py' % '_'.join(parts[-2:]))
            cands.add('test_%s_*.py' % '_'.join(parts[-2:]))
        for cand in cands:
            chosen.update(os.path.basename(p) for p in glob.glob(os.path.join(tests_dir, cand)))
    chosen.update(['test_vibe_loop.py', 'test_sandbox_core.py'])
    return sorted(c for c in chosen if os.path.isfile(os.path.join(tests_dir, c)))


def _default_worktree_factory(base_dir):
    """git worktree add --detach <tmp> HEAD; возвращает путь копии. cleanup — worktree remove --force."""
    tmp = tempfile.mkdtemp(prefix='vibe-selfcheck-')
    wt = os.path.join(tmp, 'wt')
    r = subprocess.run(['git', '-C', base_dir, 'worktree', 'add', '--detach', wt, 'HEAD'],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        shutil.rmtree(tmp, ignore_errors=True)
        raise RuntimeError('worktree add failed: %s' % (r.stderr or r.stdout)[:200])
    return wt, tmp


def _default_cleanup(wt, tmp, base_dir):
    subprocess.run(['git', '-C', base_dir, 'worktree', 'remove', '--force', wt],
                   capture_output=True, timeout=60)
    shutil.rmtree(tmp, ignore_errors=True)


def _sandbox_launch(argv, cwd, timeout, policy=None):
    """Запуск в песочнице core/sandbox (no network), если runtime доступен; иначе subprocess fallback."""
    try:
        from core.sandbox import policy as _pol
        from core.sandbox import linux as _linux
        from core.sandbox import windows as _win
        pol = policy or _pol.load_policy()
        if _linux.is_linux() and (_linux.namespaces_supported() or _linux.seccomp_supported()):
            spec = _linux.build_launch_spec(argv, pol)
            proc = _linux.launch(argv, spec, cwd=cwd)
            rc = proc.wait(timeout=timeout)
            return rc
        if _win.is_windows():
            spec = _win.build_launch_spec(argv, pol)
            proc = _win.launch(argv, spec, cwd=cwd)
            rc = proc.wait(timeout=timeout)
            return rc
    except Exception:
        pass
    r = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    return r.returncode


def _run_worker_apply(wt, patch_path, timeout, launcher=None):
    """Применить патч внутри worktree (worker-режим этого же модуля)."""
    argv = [sys.executable, '-m', 'core.vibe.selfcheck', WORKER_FLAG, wt, patch_path]
    launch = launcher or _sandbox_launch
    return launch(argv, cwd=wt, timeout=timeout)


def _run_tests(wt, test_files, timeout, launcher=None):
    argv = [sys.executable, '-m', 'pytest', '-q'] + test_files
    env = dict(os.environ)
    env['PYTHONPATH'] = wt + os.pathsep + env.get('PYTHONPATH', '')
    launch = launcher or _sandbox_launch
    try:
        if launch is _sandbox_launch:
            return _sandbox_launch(argv, cwd=wt, timeout=timeout)
        return launch(argv, cwd=wt, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124


def _run_typecheck(wt, timeout, launcher=None):
    argv = ['npm', 'run', 'typecheck', '--silent']
    launch = launcher or _sandbox_launch
    try:
        return launch(argv, cwd=wt, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124


def worker_apply(wt, patch_path):
    """Worker: применить патч внутри worktree (cwd=wt). Выход 0 = применён."""
    import patch_engine
    with open(patch_path, 'r', encoding='utf-8') as f:
        patch = json.load(f)
    res = patch_engine.apply_patch(patch)
    if isinstance(res, dict) and res.get('success'):
        return 0
    return 1


class SelfCheck:
    """Self-check патча vibe-цикла. Все внешние вызовы — через инъекции (тесты)."""

    def __init__(self, base_dir=None, max_duration_sec=DEFAULT_MAX_DURATION_SEC,
                 test_timeout_sec=DEFAULT_TEST_TIMEOUT_SEC, typecheck_timeout_sec=DEFAULT_TYPECHECK_TIMEOUT_SEC,
                 worktree_factory=None, cleanup=None, launcher=None, runner=None):
        self.base_dir = os.path.abspath(base_dir or os.getcwd())
        self.max_duration_sec = float(max_duration_sec)
        self.test_timeout_sec = float(test_timeout_sec)
        self.typecheck_timeout_sec = float(typecheck_timeout_sec)
        self._worktree_factory = worktree_factory or _default_worktree_factory
        self._cleanup = cleanup or _default_cleanup
        self._launcher = launcher
        self._runner = runner  # инъекция: (argv, cwd, timeout) -> rc (по умолчанию _sandbox_launch)

    def status(self):
        with _lock:
            return dict(_last_verdict or {'never_run': True})

    def run(self, patch):
        """-> {'success', 'verdict': 'pass'|'fail', 'reasons': [...], 'checks': {...}, 'duration_ms'}"""
        global _last_verdict
        t0 = time.perf_counter()
        reasons = []
        checks = {}
        verdict = 'fail'
        wt = tmp = None
        try:
            if not isinstance(patch, dict) or not patch.get('operations'):
                raise ValueError('patch без operations')
            targets = _targets(patch)
            checks['targets'] = targets

            # 0. preview (read-only, fail-closed)
            import patch_engine
            prev = patch_engine.preview_patch(patch)
            checks['preview'] = bool(isinstance(prev, dict) and prev.get('success'))
            if not checks['preview']:
                reasons.append('preview failed: %s' % str((prev or {}).get('error') or 'unknown')[:200])

            # 1. изолированная копия рабочей ветки
            wt, tmp = self._worktree_factory(self.base_dir)
            checks['worktree'] = wt

            # 2. применить патч в копии (worker в песочнице)
            patch_path = os.path.join(tmp, 'patch.json')
            with open(patch_path, 'w', encoding='utf-8') as f:
                json.dump(patch, f, ensure_ascii=False)
            rc = _run_worker_apply(wt, patch_path, timeout=min(120.0, self.max_duration_sec),
                                   launcher=self._launcher or self._runner)
            checks['apply_rc'] = rc
            if rc != 0:
                reasons.append('apply в worktree failed (rc=%s)' % rc)

            # 3. тесты (целевые по target_files + vibe/sandbox smoke)
            if _is_python(targets):
                test_files = _target_tests(targets, os.path.join(wt, 'tests'))
                rc = _run_tests(wt, test_files or ['tests'], timeout=min(self.test_timeout_sec, self.max_duration_sec),
                                launcher=self._launcher or self._runner)
                checks['tests_rc'] = rc
                checks['tests'] = test_files
                if rc != 0:
                    reasons.append('pytest failed (rc=%s) в песочнице' % rc)

            # 4. фронт: typecheck (+build опционально) если менялись src/package
            if _is_frontend(targets):
                rc = _run_typecheck(wt, timeout=min(self.typecheck_timeout_sec, self.max_duration_sec),
                                    launcher=self._launcher or self._runner)
                checks['typecheck_rc'] = rc
                if rc != 0:
                    reasons.append('typecheck failed (rc=%s)' % rc)

            verdict = 'pass' if not reasons else 'fail'
            success = verdict == 'pass'
        except Exception as e:
            verdict = 'fail'
            success = False
            reasons.append('self-check error (fail-closed): %s: %s' % (type(e).__name__, str(e)[:200]))
        finally:
            if wt and tmp:
                try:
                    self._cleanup(wt, tmp, self.base_dir)
                except Exception:
                    pass
            duration_ms = int((time.perf_counter() - t0) * 1000)
            result = {'success': success, 'verdict': verdict, 'reasons': reasons,
                      'checks': {k: v for k, v in checks.items() if k != 'worktree'},
                      'duration_ms': duration_ms, 'max_duration_ms': int(self.max_duration_sec * 1000)}
            with _lock:
                _last_verdict = result
            try:
                _obs().inc('vibe.selfcheck.runs')
                _obs().inc('vibe.selfcheck.%s' % verdict)
                _obs().gauge('vibe.selfcheck.last_duration_ms', duration_ms)
                _obs().emit('vibe.selfcheck', 'verdict=%s reasons=%d duration_ms=%d' % (verdict, len(reasons), duration_ms),
                            level='info' if verdict == 'pass' else 'warning')
            except Exception:
                pass
            return result


def default_self_check(patch):
    """Хук для VibeLoop (self_check=...): SelfCheck().run(patch)."""
    return SelfCheck().run(patch)


def main(argv=None):
    """Worker-режим: python -m core.vibe.selfcheck --worker <wt> <patch.json>"""
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == WORKER_FLAG:
        return worker_apply(argv[1], argv[2])
    return 2


if __name__ == '__main__':
    sys.exit(main())
