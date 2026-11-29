# -*- coding: utf-8 -*-
"""core.vibe.loop — VIBE-01 (R-054): vibe-coding loop.

Цикл: «сказал → понял → skill match (ленивая подгрузка релевантного skill) → маршрутизация
модели (core/router/matrix.py, lazy) → генерация патча → preview (PATCHMASTER) →
self-check (test_apply: tsc/pytest на overlay) → [auto-retry/self-healing VIBE-03] →
apply ТОЛЬКО после подтверждения» → self-check после apply.

Единственный путь записи в исходники — PATCHMASTER (patch_engine.py, только его API).
CRITICAL-targets (guards.is_critical_rel) → apply требует single-use confirmation token
(POST /api/vibe/runs/{id}/confirm, TTL 15 мин, params-hash — семантика Capability Gateway).
Все внешние действия (capability exec) — через Capability Gateway R-018 (engine.execute_capability).

Checkpoint/resume обязателен: state (data/vibe/state.json, STORAGE_CONTRACT §8.1 envelope)
сохраняется после каждого шага → kill -9 → resume. Все внешние вызовы (llm/router/skills/
gateway/preview/test_apply/apply) — инъекцией; в тестах моки.
R-058 (lane7 LOOPS issue #118): дополнительно per-run checkpoint (core/vibe/checkpoint.py →
data/vibe/checkpoints/<run_id>.json, atomic write, fail closed на unknown schema_version) — resume
читает последний checkpoint с диска и продолжает с последней контрольной точки, а не с начала.
"""
import asyncio
import json
import os
import re
import threading
import time

from core import obs as _obs
from guards import is_critical_rel

from . import (CONFIRMATION_CAPABILITY, CONFIRMATION_PLUGIN, MAX_RUNS, confirmation_manager,
               empty_state, journal_append, load_state, new_run_id, redact_obj, save_state)
from . import checkpoint as _ckpt
from .healing import Healer, heal
from .orchestrator import Orchestrator, extract_patch_json

WORD_RE = re.compile(r'[a-zа-яё0-9]+')

MAX_ATTEMPTS_DEFAULT = 3
MAX_RAW_EXCERPT = 4000

MODES = ('single', 'orchestrated')

STATUSES = ('running', 'preview_ready', 'applied', 'apply_failed', 'failed', 'escalated', 'cancelled')

_GEN_PROMPT = (
    'Ты — vibe-coding агент drmAIcu (local-first, учитывай ограничения контекстного окна локальных моделей).\n'
    'Задача пользователя: %s\n'
    '%s'
    'Сгенерируй ОДИН JSON-объект патча PATCHMASTER (patch_engine.py): {"patch_id": "vibe-...", "operations": '
    '[{"target_file": "...", "type": "search_and_replace", "find": "...", "replace": "..."} | '
    '{"target_file": "...", "type": "full_replace", "full_file_content": "..."} | '
    '{"target_file": "...", "type": "create", "full_file_content": "..."}]}. '
    'В ответе — ТОЛЬКО JSON, без markdown-обёрток.\n%s'
)


# --- дефолтные внешние зависимости (lazy; в тестах — инъекция) ---

def _default_llm(prompt, model=None, provider=None):
    from api.shared import get_engine
    engine = get_engine()
    if engine is None:
        raise RuntimeError('engine_unavailable: AgentEngine not loaded')
    return asyncio.run(engine.run_task(prompt, mode='fast', model=model, provider=provider))


def _default_router(task):
    try:
        from core.router.matrix import lookup  # type: ignore
        r = lookup(task)
        if isinstance(r, dict) and (r.get('model') or r.get('provider')):
            return {'model': r.get('model'), 'provider': r.get('provider'),
                    'reason': str(r.get('reason') or 'router matrix')}
    except Exception:
        pass
    return {'model': None, 'provider': 'local', 'reason': 'default local-first (core/router/matrix.py недоступен)'}


def _default_skills():
    from core.skills.manager import get_skill_manager
    return get_skill_manager()


def _default_gateway(capability_id, params, confirmation_token=None):
    from api.shared import get_engine
    engine = get_engine()
    if engine is None:
        return {'success': False, 'code': 'engine_unavailable', 'error': 'Engine not loaded'}
    return engine.execute_capability(capability_id, params=params, confirmation_token=confirmation_token)


def _default_preview(patch):
    import patch_engine
    return patch_engine.preview_patch(patch)


def _default_test_apply(patch):
    import patch_engine
    return patch_engine.test_apply(patch)


def _default_apply(patch):
    import patch_engine
    return patch_engine.apply_patch(patch)


def _default_self_check(patch):
    """lane26 R-092: self-check = SelfCheck().run(patch) — fail-closed verdict в песочнице."""
    from core.vibe.selfcheck import SelfCheck
    return SelfCheck(base_dir=os.path.abspath(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))).run(patch)


def match_skill(request, skills_mgr):
    """Детерминированный skill match: пересечение токенов запроса с name+description+capabilities. -> rec|None."""
    if skills_mgr is None:
        return None
    try:
        skills = skills_mgr.list_skills()
    except Exception:
        return None
    tokens = set(WORD_RE.findall(str(request or '').lower()))
    if not tokens:
        return None
    best, best_score = None, 0
    for rec in skills:
        if not isinstance(rec, dict) or not rec.get('valid'):
            continue
        hay = ' '.join([str(rec.get('name') or ''), str(rec.get('description') or ''),
                        ' '.join(str(c.get('name') or '') + ' ' + str(c.get('target') or '')
                                 for c in rec.get('capabilities') or [])]).lower()
        score = len(tokens & set(WORD_RE.findall(hay)))
        if score > best_score:
            best, best_score = rec, score
    return best


class VibeLoop:
    """VIBE-01 vibe-coding loop с checkpoint/resume и self-healing (VIBE-03 поверх heal())."""

    def __init__(self, llm=None, router=None, skills=None, gateway=None,
                 preview=None, test_apply=None, apply=None, self_check=None,
                 orchestrator=None, healer=None, base_dir=None, max_iterations=MAX_ATTEMPTS_DEFAULT):
        self._llm = llm
        self._router = router
        self._skills = skills
        self._gateway = gateway or _default_gateway
        self._preview = preview or _default_preview
        self._test_apply = test_apply or _default_test_apply
        self._apply = apply or _default_apply
        # lane26 R-092: self_check подключается в get_vibe_loop() (продакшн); здесь дефолт None = обратная совместимость (test_apply)
        self._self_check = self_check
        self._orchestrator = orchestrator
        self._healer = healer or Healer(max_retries=max_iterations)
        self._base_dir = base_dir
        self.max_iterations = max(1, int(max_iterations))
        self._lock = threading.RLock()

    # ------------------------------------------------------------- state helpers

    def _load(self):
        data, err = load_state(self._base_dir)
        if err:
            raise RuntimeError(err)
        if data is None:
            data = empty_state()
            save_state(data, self._base_dir)
        return data

    def _save(self, data):
        err = save_state(data, self._base_dir)
        if err:
            raise RuntimeError(err)

    def _checkpoint(self, data, run):
        run['updated_at'] = time.strftime('%Y-%m-%dT%H:%M:%S')
        with self._lock:
            self._save(data)
            cerr = _ckpt.save_checkpoint(run['run_id'], run.get('step') or '', {'run': redact_obj(run)},
                                         base_dir=self._base_dir)
            if cerr:
                raise RuntimeError(cerr)
        journal_append({'kind': 'vibe.step', 'run_id': run['run_id'], 'step': run.get('step'),
                        'status': run.get('status'), 'attempt': len(run.get('attempts') or [])},
                       base_dir=self._base_dir)
        _obs.emit('vibe.step', 'run %s step=%s status=%s' % (run['run_id'][:12], run.get('step'), run.get('status')),
                  run_id=run['run_id'], step=run.get('step'), status=run.get('status'))

    def _set_step(self, data, run, step):
        run['step'] = step
        self._checkpoint(data, run)

    # ------------------------------------------------------------- read API

    def list_runs(self, limit=50):
        data = self._load()
        runs = sorted(data['runs'].values(), key=lambda r: r.get('created_at', ''), reverse=True)
        try:
            limit = max(1, min(int(limit), MAX_RUNS))
        except (TypeError, ValueError):
            limit = 50
        return [self._public(r) for r in runs[:limit]]

    def get_run(self, run_id):
        data = self._load()
        run = data['runs'].get(str(run_id or ''))
        return self._public(run) if run else None

    def get_checkpoint(self, run_id):
        """R-058: per-run checkpoint (data/vibe/checkpoints/<run_id>.json) или {'run_id', 'error'} при fail closed. Read-only."""
        try:
            return _ckpt.load_checkpoint(run_id, base_dir=self._base_dir)
        except (RuntimeError, ValueError) as e:
            return {'run_id': str(run_id or ''), 'error': str(e)}

    def list_checkpoints(self, limit=200):
        """R-058: список checkpoint-файлов (read-only)."""
        return _ckpt.list_checkpoints(base_dir=self._base_dir, limit=limit)

    def metrics(self):
        data = self._load()
        c = data.get('counters') or {}
        total = int(c.get('runs_total') or 0)
        first = int(c.get('first_iteration_success') or 0)
        return {
            'counters': dict(c),
            'vibe_first_iteration_success_rate': round(first / total, 4) if total else None,
            'target_first_iteration_success': 0.40,
        }

    def status(self):
        data = self._load()
        runs = list(data['runs'].values())
        active = [r['run_id'] for r in runs if r.get('status') == 'running']
        return {'runs_total': len(runs), 'active': active, 'max_runs': MAX_RUNS,
                'checkpoints': len(self.list_checkpoints()),
                'metrics': self.metrics(), 'modes': list(MODES)}

    @staticmethod
    def _public(run):
        out = dict(run or {})
        attempts = []
        for a in out.get('attempts') or []:
            a = dict(a)
            if 'raw_excerpt' in a:
                a['raw_excerpt'] = redact_obj(a['raw_excerpt'])
            attempts.append(a)
        out['attempts'] = attempts
        return out

    # ------------------------------------------------------------- external deps

    def _call_llm(self, prompt, model=None, provider=None):
        fn = self._llm or _default_llm
        return fn(prompt, model=model, provider=provider)

    def _call_router(self, task):
        fn = self._router or _default_router
        r = fn(task)
        return r if isinstance(r, dict) else {'model': None, 'provider': None, 'reason': str(r)}

    def _skills_mgr(self):
        if self._skills is not None:
            return self._skills
        try:
            return _default_skills()
        except Exception:
            return None

    def exec_action(self, capability_id, params=None, confirmation_token=None):
        """Внешнее действие строго через Capability Gateway (R-018); WRITE/CRITICAL — со single-use token."""
        return self._gateway(str(capability_id or ''), params or {}, confirmation_token)

    def _self_check_patch(self, patch):
        if self._self_check is not None:
            r = self._self_check(patch)
            return r if isinstance(r, dict) else {'success': bool(r)}
        return self._test_apply(patch)

    # ------------------------------------------------------------- confirmation (CRITICAL apply)

    def _patch_targets(self, patch):
        return [str(op.get('target_file') or '') for op in (patch or {}).get('operations') or []]

    def request_confirmation(self, run_id):
        """Single-use token для CRITICAL apply (TTL 15 мин, params-hash = run_id + patch_id + targets)."""
        run = self.get_run(run_id)
        if run is None:
            return {'success': False, 'code': 'not_found', 'error': 'run not found: %s' % run_id}
        patch = run.get('patch')
        if not patch:
            return {'success': False, 'code': 'no_patch', 'error': 'run has no pending patch'}
        targets = self._patch_targets(patch)
        params = {'run_id': run['run_id'], 'patch_id': str(patch.get('patch_id') or ''), 'targets': targets}
        item = confirmation_manager(self._base_dir).create(
            CONFIRMATION_PLUGIN, CONFIRMATION_CAPABILITY, params, 'critical', 'critical')
        journal_append({'kind': 'vibe.confirm', 'run_id': run['run_id'], 'confirmation_id': item['id'],
                        'targets': targets}, base_dir=self._base_dir)
        return {'success': True, 'confirmation_id': item['id'], 'expires_in': item.get('expires_in', 900),
                'params': {'run_id': run['run_id'], 'patch_id': params['patch_id']}}

    def _consume_confirmation(self, run, token):
        targets = self._patch_targets(run.get('patch') or {})
        params = {'run_id': run['run_id'], 'patch_id': str((run.get('patch') or {}).get('patch_id') or ''),
                  'targets': targets}
        from core.plugins.confirmations import ConfirmationError
        try:
            confirmation_manager(self._base_dir).consume(
                str(token or ''), CONFIRMATION_PLUGIN, CONFIRMATION_CAPABILITY, 'critical', 'critical', params)
            return None
        except ConfirmationError as e:
            return {'success': False, 'code': 'confirmation_invalid', 'error': str(e)}

    # ------------------------------------------------------------- apply

    def apply_run(self, run_id, confirmation_token=None):
        """Apply pending patch через PATCHMASTER (единственный путь записи). CRITICAL targets → token обязателен."""
        data = self._load()
        run = data['runs'].get(str(run_id or ''))
        if run is None:
            return {'success': False, 'code': 'not_found', 'error': 'run not found: %s' % run_id}
        if run.get('status') in ('applied',):
            return {'success': True, 'run': self._public(run), 'already_applied': True}
        if not run.get('patch'):
            return {'success': False, 'code': 'no_patch', 'error': 'run has no pending patch (status=%s)' % run.get('status')}
        if run.get('status') not in ('preview_ready', 'failed', 'escalated', 'running'):
            return {'success': False, 'code': 'bad_status', 'error': 'cannot apply run in status %s' % run.get('status')}
        patch = run['patch']
        targets = self._patch_targets(patch)
        critical = any(is_critical_rel(t) for t in targets)
        run['confirmation_required'] = bool(critical)
        if critical and not confirmation_token:
            self._checkpoint(data, run)
            return {'success': False, 'code': 'confirmation_required',
                    'error': 'patch touches CRITICAL targets: %s — требуется single-use confirmation token '
                             '(POST /api/vibe/runs/%s/confirm)' % (', '.join(t for t in targets if is_critical_rel(t)), run_id),
                    'critical_targets': [t for t in targets if is_critical_rel(t)],
                    'run': self._public(run)}
        if critical:
            cerr = self._consume_confirmation(run, confirmation_token)
            if cerr:
                return dict(cerr, run=self._public(run))
        self._set_step(data, run, 'apply')
        try:
            res = self._apply(patch)
        except Exception as e:
            run['status'] = 'apply_failed'
            run['error'] = str(e)[:300]
            self._checkpoint(data, run)
            return {'success': False, 'code': 'apply_failed', 'error': str(e)[:300], 'run': self._public(run)}
        run['applied'] = redact_obj(res) if isinstance(res, dict) else {'result': str(res)[:500]}
        run['status'] = 'applied' if isinstance(res, dict) and res.get('success') else 'apply_failed'
        if run['status'] != 'applied':
            run['error'] = str((res or {}).get('error') or 'apply failed')[:300]
        with self._lock:
            data['counters']['applied'] = int(data['counters'].get('applied') or 0) + (1 if run['status'] == 'applied' else 0)
        self._checkpoint(data, run)
        journal_append({'kind': 'vibe.apply', 'run_id': run['run_id'], 'status': run['status'],
                        'critical': critical, 'targets': targets}, base_dir=self._base_dir)
        _obs.inc('vibe.applied' if run['status'] == 'applied' else 'vibe.apply_failed')
        _obs.emit('vibe.apply', 'run %s apply → %s' % (run['run_id'][:12], run['status']), run_id=run['run_id'])
        return {'success': run['status'] == 'applied', 'run': self._public(run)}

    # ------------------------------------------------------------- generation step (healing)

    def _generate_step(self, data, run, text, skill, route, mode):
        """Один attempt: llm → extract patch → preview → self-check. Возвращает dict для heal()."""
        def step(variant):
            attempt_no = variant.get('attempt') or (len(run.get('attempts') or []) + 1)
            self._set_step(data, run, 'generate')
            skill_block = ''
            if skill:
                instr = ''
                try:
                    rec = self._skills_mgr().get(skill['name'])
                    instr = (rec.instructions if rec is not None else '')[:4000]
                except Exception:
                    instr = ''
                skill_block = 'Релевантный skill %s (инструкции, только он подгружен):\n%s\n' % (skill.get('name'), instr)
            prompt = _GEN_PROMPT % (text, skill_block,
                                    ('\nМодель: %s/%s (%s)' % (variant.get('provider'), variant.get('model'),
                                                               variant.get('reason') or 'route'))
                                    + (variant.get('prompt_suffix') or ''))
            try:
                raw = self._call_llm(prompt, model=variant.get('model'), provider=variant.get('provider'))
            except Exception as e:
                rec = {'attempt': attempt_no, 'model': variant.get('model'), 'provider': variant.get('provider'),
                       'ok': False, 'signal': 'tool_call_invalid', 'error': str(e)[:300]}
                run.setdefault('attempts', []).append(rec)
                self._checkpoint(data, run)
                return {'ok': False, 'signal': 'tool_call_invalid', 'feedback': str(e)[:500]}
            patch = extract_patch_json(raw)
            if patch is None:
                rec = {'attempt': attempt_no, 'model': variant.get('model'), 'provider': variant.get('provider'),
                       'ok': False, 'signal': 'tool_call_invalid', 'error': 'no valid patch JSON',
                       'raw_excerpt': str(raw)[:MAX_RAW_EXCERPT]}
                run.setdefault('attempts', []).append(rec)
                self._checkpoint(data, run)
                return {'ok': False, 'signal': 'tool_call_invalid',
                        'feedback': 'ответ не содержит валидный JSON-патч с operations'}
            patch.setdefault('patch_id', 'vibe-' + run['run_id'])
            self._set_step(data, run, 'preview')
            try:
                prev = self._preview(patch)
            except Exception as e:
                prev = {'success': False, 'error': str(e)[:300]}
            if not isinstance(prev, dict) or not prev.get('success'):
                rec = {'attempt': attempt_no, 'model': variant.get('model'), 'provider': variant.get('provider'),
                       'ok': False, 'signal': 'self_check_failed', 'patch_id': patch.get('patch_id'),
                       'error': str((prev or {}).get('error') or 'preview failed')[:300]}
                run.setdefault('attempts', []).append(rec)
                self._checkpoint(data, run)
                return {'ok': False, 'signal': 'self_check_failed',
                        'feedback': 'preview: %s' % str((prev or {}).get('error') or 'failed')[:500]}
            self._set_step(data, run, 'self_check')
            sc = self._self_check_patch(patch)
            if not (isinstance(sc, dict) and sc.get('success')):
                rec = {'attempt': attempt_no, 'model': variant.get('model'), 'provider': variant.get('provider'),
                       'ok': False, 'signal': 'self_check_failed', 'patch_id': patch.get('patch_id'),
                       'error': str((sc or {}).get('error') or 'self-check failed')[:300]}
                run.setdefault('attempts', []).append(rec)
                self._checkpoint(data, run)
                return {'ok': False, 'signal': 'self_check_failed',
                        'feedback': 'self-check: %s' % str((sc or {}).get('error') or 'failed')[:500]}
            rec = {'attempt': attempt_no, 'model': variant.get('model'), 'provider': variant.get('provider'),
                   'ok': True, 'patch_id': patch.get('patch_id'),
                   'raw_excerpt': str(raw)[:MAX_RAW_EXCERPT]}
            run.setdefault('attempts', []).append(rec)
            run['patch'] = patch
            run['preview'] = redact_obj(prev)
            run['self_check'] = redact_obj(sc) if isinstance(sc, dict) else {'success': True}
            self._checkpoint(data, run)
            return {'ok': True, 'result': patch}
        return step

    def _orchestrated_step(self, data, run, text, route):
        """VIBE-02: генерация оркестратором (multi-model + judge), далее тот же preview/self-check."""
        def step(variant):
            attempt_no = variant.get('attempt') or (len(run.get('attempts') or []) + 1)
            self._set_step(data, run, 'generate')
            orch = self._orchestrator
            if orch is None:
                orch = Orchestrator(llm=self._llm, router=self._router,
                                    judge=None, self_check=self._self_check_patch)
            try:
                res = orch.run(text, base_route=route)
            except Exception as e:
                run.setdefault('attempts', []).append(
                    {'attempt': attempt_no, 'ok': False, 'signal': 'self_check_failed', 'error': str(e)[:300]})
                self._checkpoint(data, run)
                return {'ok': False, 'signal': 'self_check_failed', 'feedback': str(e)[:500]}
            if not res.get('success') or not res.get('patch'):
                run.setdefault('attempts', []).append(
                    {'attempt': attempt_no, 'ok': False, 'signal': 'self_check_failed',
                     'error': str(res.get('error') or 'orchestrator: no winner')[:300],
                     'subtasks': res.get('subtasks')})
                self._checkpoint(data, run)
                return {'ok': False, 'signal': 'self_check_failed',
                        'feedback': 'orchestrator: %s' % str(res.get('error') or 'no winner')[:500]}
            patch = res['patch']
            patch.setdefault('patch_id', 'vibe-' + run['run_id'])
            run['orchestration'] = redact_obj(res.get('subtasks'))
            self._set_step(data, run, 'preview')
            prev = self._preview(patch)
            if not isinstance(prev, dict) or not prev.get('success'):
                run.setdefault('attempts', []).append(
                    {'attempt': attempt_no, 'ok': False, 'signal': 'self_check_failed', 'patch_id': patch.get('patch_id'),
                     'error': str((prev or {}).get('error') or 'preview failed')[:300]})
                self._checkpoint(data, run)
                return {'ok': False, 'signal': 'self_check_failed',
                        'feedback': 'preview: %s' % str((prev or {}).get('error') or 'failed')[:500]}
            self._set_step(data, run, 'self_check')
            sc = self._self_check_patch(patch)
            if not (isinstance(sc, dict) and sc.get('success')):
                run.setdefault('attempts', []).append(
                    {'attempt': attempt_no, 'ok': False, 'signal': 'self_check_failed', 'patch_id': patch.get('patch_id'),
                     'error': str((sc or {}).get('error') or 'self-check failed')[:300]})
                self._checkpoint(data, run)
                return {'ok': False, 'signal': 'self_check_failed',
                        'feedback': 'self-check: %s' % str((sc or {}).get('error') or 'failed')[:500]}
            run.setdefault('attempts', []).append({'attempt': attempt_no, 'ok': True, 'patch_id': patch.get('patch_id')})
            run['patch'] = patch
            run['preview'] = redact_obj(prev)
            run['self_check'] = redact_obj(sc) if isinstance(sc, dict) else {'success': True}
            self._checkpoint(data, run)
            return {'ok': True, 'result': patch}
        return step

    # ------------------------------------------------------------- run / resume / cancel / feedback

    def run(self, request, mode='single', apply=False, max_iterations=None, confirmation_token=None):
        """VIBE-01: полный цикл. -> {'success', 'run'} (run в preview_ready/applied/failed/escalated)."""
        text = str(request or '').strip()
        if not text:
            return {'success': False, 'code': 'empty_request', 'error': 'пустой запрос'}
        if mode not in MODES:
            return {'success': False, 'code': 'bad_mode', 'error': 'mode must be one of %s' % (MODES,)}
        mi = max(1, int(max_iterations or self.max_iterations))
        data = self._load()
        with self._lock:
            if len(data['runs']) >= MAX_RUNS:
                oldest = sorted(data['runs'].values(), key=lambda r: r.get('created_at', ''))
                for r in oldest[: len(data['runs']) - MAX_RUNS + 1]:
                    data['runs'].pop(r['run_id'], None)
            run = {
                'run_id': new_run_id(), 'request': text[:4000], 'mode': mode,
                'status': 'running', 'step': 'understand', 'skill': None, 'route': None,
                'attempts': [], 'patch': None, 'preview': None, 'self_check': None,
                'applied': None, 'error': '', 'confirmation_required': False,
                'apply_requested': bool(apply), 'max_iterations': mi,
                'created_at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'updated_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
                'finished_at': '',
            }
            data['runs'][run['run_id']] = run
            data['counters']['runs_total'] = int(data['counters'].get('runs_total') or 0) + 1
            self._checkpoint(data, run)
        journal_append({'kind': 'vibe.run', 'run_id': run['run_id'], 'mode': mode, 'request': text[:500]},
                       base_dir=self._base_dir)
        _obs.inc('vibe.runs')
        _obs.emit('vibe.run', 'vibe run %s mode=%s' % (run['run_id'][:12], mode), run_id=run['run_id'], mode=mode)
        try:
            self._set_step(data, run, 'skill_match')
            skill = match_skill(text, self._skills_mgr())
            run['skill'] = {'name': skill['name'], 'description': skill.get('description', '')} if skill else None
            self._checkpoint(data, run)
            self._set_step(data, run, 'route')
            run['route'] = self._call_router(text)
            self._checkpoint(data, run)
            step = self._orchestrated_step(data, run, text, run['route']) if mode == 'orchestrated' \
                else self._generate_step(data, run, text, run['skill'], run['route'], mode)
            healer = Healer(max_retries=mi, alternate_models=self._alternates(run['route']))
            res = heal(step, run['route'], healer, max_retries=mi)
            with self._lock:
                data = self._load()
                run = data['runs'][run['run_id']]
                if res['ok']:
                    run['status'] = 'preview_ready'
                    run['step'] = 'done'
                    if len(run.get('attempts') or []) == 1:
                        data['counters']['first_iteration_success'] = int(
                            data['counters'].get('first_iteration_success') or 0) + 1
                else:
                    run['status'] = 'escalated' if res['escalated'] else 'failed'
                    run['step'] = 'escalate' if res['escalated'] else 'failed'
                    run['error'] = ('escalated after %d attempts (signals: %s)' % (
                        res['attempts'], ', '.join(res['signals'])))[:500] if res['escalated'] else \
                        ('failed after %d attempts' % res['attempts'])
                    if res['escalated']:
                        data['counters']['escalations'] = int(data['counters'].get('escalations') or 0) + 1
                        _obs.inc('vibe.escalations')
                        _obs.emit('vibe.escalate', 'run %s escalated after %d attempts' % (run['run_id'][:12], res['attempts']),
                                  level='warning', run_id=run['run_id'], signals=res['signals'])
                data['counters']['heal_retries'] = int(data['counters'].get('heal_retries') or 0) + max(0, res['attempts'] - 1)
                run['finished_at'] = time.strftime('%Y-%m-%dT%H:%M:%S')
                self._save(data)
                self._checkpoint(data, run)
            if res['ok']:
                with self._lock:
                    data['counters']['runs_success'] = int(data['counters'].get('runs_success') or 0) + 1
                    self._save(data)
                _obs.inc('vibe.runs_success')
                if run.get('apply_requested'):
                    return self.apply_run(run['run_id'], confirmation_token=confirmation_token)
            return {'success': res['ok'], 'run': self._public(run),
                    'escalated': res['escalated'], 'attempts': res['attempts']}
        except Exception as e:
            with self._lock:
                data = self._load()
                run = data['runs'].get(run['run_id'])
                if run is not None:
                    run['status'] = 'failed'
                    run['error'] = str(e)[:300]
                    run['finished_at'] = time.strftime('%Y-%m-%dT%H:%M:%S')
                    self._checkpoint(data, run)
            _obs.emit('vibe.run', 'run failed: %s' % str(e)[:200], level='error')
            return {'success': False, 'code': 'internal_error', 'error': str(e)[:300]}

    def _alternates(self, route):
        """Альтернативные модели для self-healing retry (fallback chain engine), без дублей базового route."""
        alts = []
        try:
            from api.shared import get_engine
            engine = get_engine()
            if engine is not None:
                for c in engine.fallback_chain() or []:
                    m = {'model': c.get('model'), 'provider': c.get('provider')}
                    if (m.get('model'), m.get('provider')) != (route.get('model'), route.get('provider')):
                        alts.append(m)
        except Exception:
            pass
        return alts[:2]

    def resume(self, run_id, confirmation_token=None):
        """R-058 resume после kill -9: per-run checkpoint (data/vibe/checkpoints/<run_id>.json); если run выпал
        из state.json (eviction/потеря), восстанавливается из checkpoint. Продолжение с последней контрольной
        точки (attempts сохранены), не с начала. CRITICAL apply по-прежнему требует свежий single-use token
        (confirmation_token → apply_run; семантика Capability Gateway сохранена)."""
        try:
            cp = _ckpt.load_checkpoint(run_id, base_dir=self._base_dir)
        except (RuntimeError, ValueError) as e:
            return {'success': False, 'code': 'checkpoint_unreadable', 'error': str(e)}
        data = self._load()
        run = data['runs'].get(str(run_id or ''))
        restored = False
        if run is None and cp is not None:
            cand = dict((cp.get('state') or {}).get('run') or {})
            if cand.get('run_id') == str(run_id or ''):
                run = cand
                with self._lock:
                    data['runs'][run['run_id']] = run
                    self._save(data)
                restored = True
        if run is None:
            return {'success': False, 'code': 'not_found', 'error': 'run not found: %s' % run_id}
        if run.get('status') not in ('running', 'failed', 'escalated'):
            return {'success': False, 'code': 'bad_status',
                    'error': 'cannot resume run in status %s' % run.get('status')}
        from_step = run.get('step')
        with self._lock:
            run['status'] = 'running'
            run['step'] = 'resume'
            run['error'] = ''
            self._checkpoint(data, run)
        journal_append({'kind': 'vibe.resume', 'run_id': run['run_id'], 'from_step': from_step,
                        'checkpoint_step': (cp or {}).get('step'), 'restored_from_checkpoint': restored},
                       base_dir=self._base_dir)
        text = run.get('request') or ''
        mi = int(run.get('max_iterations') or self.max_iterations)
        try:
            if run.get('mode') == 'orchestrated':
                step = self._orchestrated_step(data, run, text, run.get('route') or {})
            else:
                step = self._generate_step(data, run, text, run.get('skill'), run.get('route') or {}, run.get('mode'))
            healer = Healer(max_retries=max(1, mi - len(run.get('attempts') or [])),
                            alternate_models=self._alternates(run.get('route') or {}))
            res = heal(step, run.get('route') or {}, healer, max_retries=max(1, mi - len(run.get('attempts') or [])))
            with self._lock:
                data = self._load()
                run = data['runs'][run['run_id']]
                if res['ok']:
                    run['status'] = 'preview_ready'
                    run['step'] = 'done'
                else:
                    run['status'] = 'escalated' if res['escalated'] else 'failed'
                    run['error'] = ('escalated on resume after %d attempts' % res['attempts'])[:500]
                run['finished_at'] = time.strftime('%Y-%m-%dT%H:%M:%S')
                self._checkpoint(data, run)
            if res['ok'] and run.get('apply_requested') and not run.get('applied'):
                return self.apply_run(run['run_id'], confirmation_token=confirmation_token)
            return {'success': res['ok'], 'run': self._public(run), 'attempts': res['attempts']}
        except Exception as e:
            return {'success': False, 'code': 'internal_error', 'error': str(e)[:300]}

    def cancel(self, run_id):
        data = self._load()
        run = data['runs'].get(str(run_id or ''))
        if run is None:
            return {'success': False, 'code': 'not_found', 'error': 'run not found: %s' % run_id}
        if run.get('status') in ('applied', 'cancelled'):
            return {'success': False, 'code': 'bad_status', 'error': 'cannot cancel run in status %s' % run.get('status')}
        with self._lock:
            run['status'] = 'cancelled'
            run['finished_at'] = time.strftime('%Y-%m-%dT%H:%M:%S')
            data['counters']['cancelled'] = int(data['counters'].get('cancelled') or 0) + 1
            self._checkpoint(data, run)
        journal_append({'kind': 'vibe.cancel', 'run_id': run['run_id']}, base_dir=self._base_dir)
        _obs.inc('vibe.cancelled')
        return {'success': True, 'run': self._public(run)}

    def record_selfcheck(self, run_id, verdict):
        """lane26 R-092: записать verdict полного self-check (песочница) в run + journal. Read-only к коду."""
        from . import journal_append, redact_obj
        data = self._load()
        run = data['runs'].get(str(run_id or ''))
        if run is None:
            return {'success': False, 'code': 'not_found', 'error': 'run not found: %s' % run_id}
        with self._lock:
            run['selfcheck_full'] = redact_obj(verdict) if isinstance(verdict, dict) else {'verdict': str(verdict)}
            self._checkpoint(data, run)
        journal_append({'kind': 'vibe.selfcheck', 'run_id': run['run_id'],
                        'verdict': (verdict or {}).get('verdict'), 'reasons': (verdict or {}).get('reasons') or [],
                        'duration_ms': (verdict or {}).get('duration_ms')}, base_dir=self._base_dir)
        return {'success': True, 'run': self._public(run)}

    def feedback(self, run_id, verdict, note=''):
        """VIBE-03: user_thumbs_down → auto-retry с другой моделью/промптом (без запроса пользователю), затем escalation."""
        if verdict not in ('thumbs_down', 'ok'):
            return {'success': False, 'code': 'bad_verdict', 'error': "verdict must be 'thumbs_down' or 'ok'"}
        data = self._load()
        run = data['runs'].get(str(run_id or ''))
        if run is None:
            return {'success': False, 'code': 'not_found', 'error': 'run not found: %s' % run_id}
        if verdict == 'ok':
            return {'success': True, 'run': self._public(run)}
        journal_append({'kind': 'vibe.feedback', 'run_id': run['run_id'], 'verdict': verdict, 'note': str(note)[:300]},
                       base_dir=self._base_dir)
        with self._lock:
            run['status'] = 'running'
            run['step'] = 'heal'
            self._checkpoint(data, run)
        text = run.get('request') or ''
        mi = int(run.get('max_iterations') or self.max_iterations)
        healer = Healer(max_retries=mi, alternate_models=self._alternates(run.get('route') or {}))
        healer.record_failure('user_thumbs_down')
        healer.record_feedback('user thumbs down: %s' % str(note)[:300])
        if run.get('mode') == 'orchestrated':
            step = self._orchestrated_step(data, run, text, run.get('route') or {})
        else:
            step = self._generate_step(data, run, text, run.get('skill'), run.get('route') or {}, run.get('mode'))
        res = heal(step, run.get('route') or {}, healer, max_retries=mi)
        with self._lock:
            data = self._load()
            run = data['runs'][run['run_id']]
            if res['ok']:
                run['status'] = 'preview_ready'
                run['step'] = 'done'
            else:
                run['status'] = 'escalated' if res['escalated'] else 'failed'
                run['error'] = ('escalated after thumbs_down + %d retries' % res['attempts'])[:500]
                if res['escalated']:
                    data['counters']['escalations'] = int(data['counters'].get('escalations') or 0) + 1
            run['finished_at'] = time.strftime('%Y-%m-%dT%H:%M:%S')
            self._checkpoint(data, run)
        _obs.inc('vibe.heal_retries', max(0, res['attempts'] - 1))
        return {'success': res['ok'], 'run': self._public(run), 'escalated': res['escalated'], 'attempts': res['attempts']}


_LOOP = None
_LOOP_LOCK = threading.Lock()


def get_vibe_loop():
    """Lazy singleton (как core.voice.loop.get_loop); тесты — через set_vibe_loop()."""
    global _LOOP
    with _LOOP_LOCK:
        if _LOOP is None:
            _LOOP = VibeLoop(self_check=_default_self_check)  # lane26 R-092: self-check в изолированной песочнице
        return _LOOP


def set_vibe_loop(loop):
    global _LOOP
    with _LOOP_LOCK:
        _LOOP = loop
