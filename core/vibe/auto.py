# -*- coding: utf-8 -*-
"""core.vibe.auto — Lane9 AUTO (Phase E tail, issue #124): R-064 AUTO-01 — autonomous long-running dev loop.

Автономный долгий цикл поверх vibe + council + checkpoint (R-054..R-059):
задача → план (LLM-планировщик, deterministic fallback) → шаги (каждый — `VibeLoop.run`: generate →
preview → self-check → [apply]) → при спорном/упавшем шаге — council (R-057, `run_council`, только вызов)
→ checkpoint после каждого шага (R-058, `core/vibe/checkpoint.py`) → продолжение.

- CRITICAL-шаги — ТОЛЬКО через confirmation UI: single-use token (TTL 15 мин, params-hash — семантика
  Capability Gateway R-018, `core/plugins/confirmations.py` через `core.vibe.confirmation_manager`).
  Без валидного токена CRITICAL apply НЕ выполняется (fail closed): цикл встает в `awaiting_confirmation`,
  `resume(cycle_id, confirmation_token=...)` применяет шаг и продолжает цикл.
- Kill-switch: `stop(cycle_id)` / `kill_all()` — persisted флаг + in-memory event; цикл останавливается
  между шагами, статус `killed`, запись в journal. `resume` после kill -9 читает последний checkpoint с диска
  и продолжает цикл с последней контрольной точки (не с начала).
- Лимиты: `max_tasks` (задач за цикл), `max_hours` (время цикла), `max_tasks_per_hour` (rate limit) —
  при превышении статус `limit_reached`, цикл останавливается, запись в journal.
- Метрики: `auto_loop_tasks_per_hour` (gauge в `core/obs` + в `metrics()`), counters, journal.

Persistence (reuse core.vibe primitives, base_dir = `data/vibe/auto/`, gitignored кроме README):
`state.json` (envelope STORAGE_CONTRACT §8.1, atomic, fail closed), `journal.jsonl` (redaction SEC-02, cap),
`checkpoints/<cycle_id>.json` (per-step, R-058), `confirmations.json` (single-use tokens).

Все внешние зависимости (loop/planner-llm/council) — инъекции; в тестах — моки/deterministic fixtures.
Local-first: дефолтные LLM — локальные модели через engine (lazy), fallback — deterministic plan.
"""
import asyncio
import json
import os
import re
import threading
import time

from core import obs as _obs

from . import (VIBE_DIR, empty_state, journal_append, journal_read, load_state,
               new_run_id, redact_obj, save_state)
from . import checkpoint as _ckpt
from .loop import MODES, get_vibe_loop

AUTO_DIR = os.path.join(VIBE_DIR, 'auto')

MAX_CYCLES = 50
MAX_PLAN = 10
MAX_TASK_STARTS = 1000
TPH_WINDOW_SEC = 3600

DEFAULT_MAX_TASKS = 5
MAX_TASKS_CAP = 20
DEFAULT_MAX_HOURS = 8.0
MAX_HOURS_CAP = 24.0
DEFAULT_MAX_TASKS_PER_HOUR = 20
MAX_TPH_CAP = 120

STATUSES = ('running', 'awaiting_confirmation', 'done', 'failed', 'killed', 'limit_reached')

_AUTO_COUNTERS = {
    'cycles_total': 0, 'cycles_done': 0, 'cycles_failed': 0, 'cycles_killed': 0,
    'cycles_limit': 0, 'tasks_total': 0, 'tasks_done': 0, 'tasks_failed': 0,
    'council_calls': 0, 'confirmations_required': 0,
}

_PLAN_PROMPT = (
    'Ты — планировщик автономного dev-цикла drmAIcu (local-first). Разбей задачу на подзадачи (не более %d). '
    'Верни ТОЛЬКО JSON-массив строк, без markdown-оберток и пояснений.\nЗадача: %s'
)

_COUNCIL_QUESTION = (
    'Автономный цикл drmAIcu (R-064) упал на шаге. Стоит ли повторить шаг или abort? '
    'Шаг: %s\nОшибка: %s\nОтветь вердиктом; если продолжать нельзя — напиши ABORT.\n'
)

_ABORT_RE = re.compile(r'(?i)\b(abort|stop|стоп|отклон\w*|не\s+продолжать|прервать)\b')
_WORD_RE = re.compile(r'[a-zа-яё0-9]+')


def _default_llm(prompt, model=None, provider=None):
    from api.shared import get_engine
    engine = get_engine()
    if engine is None:
        raise RuntimeError('engine_unavailable: AgentEngine not loaded')
    return asyncio.run(engine.run_task(prompt, mode='fast', model=model, provider=provider))


def _split_sentences(task, cap):
    """Deterministic fallback-план: режем по предложениям/строкам, cap."""
    text = str(task or '').strip()
    if not text:
        return []
    parts = [p.strip() for p in re.split(r'(?<=[.!?])\s+|\n+', text) if p.strip()]
    if len(parts) <= 1:
        return [text]
    return parts[:cap]


def parse_str_array(raw, cap):
    """-> list[str] из первого валидного JSON-массива строк в тексте LLM | None."""
    text = str(raw or '')
    decoder = json.JSONDecoder()
    idx = 0
    while idx < len(text):
        brace = text.find('[', idx)
        if brace == -1:
            break
        try:
            obj, end = decoder.raw_decode(text, brace)
        except ValueError:
            idx = brace + 1
            continue
        if isinstance(obj, list) and obj and all(isinstance(x, str) and x.strip() for x in obj):
            return [x.strip()[:500] for x in obj[:cap]]
        idx = end
    return None


def _load_agents():
    """Read-only agents.json (как api/routes_agents.py) -> active agents для council; fallback — 2 дефолта."""
    try:
        base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        with open(os.path.join(base, 'agents.json'), 'r', encoding='utf-8') as f:
            agents = json.load(f)
        active = [a for a in agents if isinstance(a, dict) and a.get('enabled', True)]
        if active:
            return active
    except Exception:
        pass
    return [
        {'name': 'planner', 'enabled': True,
         'systemPrompt': 'Ты инженер-планировщик. Отвечай кратко, на русском.'},
        {'name': 'critic', 'enabled': True,
         'systemPrompt': 'Ты критик-ревьюер. Отвечай кратко, на русском.'},
    ]


def _default_council_fn(question, context):
    """R-057 council для спорных шагов: run_council (только вызов, read-only) поверх engine._query_model."""
    from api.shared import get_engine
    from core.agents.council import run_council
    engine = get_engine()
    if engine is None:
        raise RuntimeError('engine_unavailable: AgentEngine not loaded')

    async def query_fn(candidate, messages, timeout=120.0):
        return await engine._query_model(candidate, messages, timeout=timeout)

    return asyncio.run(run_council(question, _load_agents(), query_fn=query_fn, rounds=1))


class AutoLoop:
    """R-064 AUTO-01: автономный цикл задача → план → шаги (VibeLoop) → self-check → council → checkpoint."""

    def __init__(self, loop=None, planner=None, llm=None, council_fn=None, base_dir=None,
                 now_fn=None, max_plan=MAX_PLAN):
        self._loop = loop
        self._planner = planner
        self._llm = llm
        self._council_fn = council_fn
        self._base = os.path.abspath(base_dir) if base_dir else AUTO_DIR
        self._now = now_fn or time.time
        self.max_plan = max(1, int(max_plan))
        self._lock = threading.RLock()
        self._kill_events = {}
        self._threads = {}

    # ------------------------------------------------------------- state helpers

    def _load(self):
        data, err = load_state(self._base)
        if err:
            raise RuntimeError(err)
        if data is None:
            data = {'cycles': {}, 'task_starts': [], 'global_kill': False,
                    'counters': dict(empty_state()['counters'])}
            save_state(data, self._base)
        data.setdefault('cycles', {})
        data.setdefault('task_starts', [])
        data.setdefault('global_kill', False)
        counters = data.setdefault('counters', {})
        for k, v in _AUTO_COUNTERS.items():
            counters.setdefault(k, v)
        return data

    def _save(self, data):
        err = save_state(data, self._base)
        if err:
            raise RuntimeError(err)

    def _checkpoint(self, cycle, data):
        cycle['updated_at'] = time.strftime('%Y-%m-%dT%H:%M:%S')
        with self._lock:
            self._save(data)
            cerr = _ckpt.save_checkpoint(cycle['cycle_id'], cycle.get('step') or '',
                                         {'cycle': redact_obj(cycle)}, base_dir=self._base)
            if cerr:
                raise RuntimeError(cerr)

    def _journal(self, entry):
        return journal_append(entry, base_dir=self._base)

    def _vibe_loop(self):
        return self._loop if self._loop is not None else get_vibe_loop()

    @staticmethod
    def _public(cycle):
        return redact_obj(dict(cycle or {}))

    # ------------------------------------------------------------- read API

    def list_cycles(self, limit=50):
        data = self._load()
        cycles = sorted(data['cycles'].values(), key=lambda c: c.get('created_at', ''), reverse=True)
        try:
            limit = max(1, min(int(limit), MAX_CYCLES))
        except (TypeError, ValueError):
            limit = 50
        return [self._public(c) for c in cycles[:limit]]

    def get_cycle(self, cycle_id):
        data = self._load()
        cycle = data['cycles'].get(str(cycle_id or ''))
        return self._public(cycle) if cycle else None

    def get_checkpoint(self, cycle_id):
        """R-058 checkpoint цикла (data/vibe/auto/checkpoints/<cycle_id>.json) или {'cycle_id', 'error'} — fail closed."""
        try:
            return _ckpt.load_checkpoint(cycle_id, base_dir=self._base)
        except (RuntimeError, ValueError) as e:
            return {'cycle_id': str(cycle_id or ''), 'error': str(e)}

    def journal(self, limit=100, cycle_id=''):
        rows = journal_read(limit=limit, base_dir=self._base)
        if cycle_id:
            rows = [r for r in rows if r.get('cycle_id') == cycle_id]
        return rows

    def _tasks_per_hour(self, data):
        now = self._now()
        starts = data.get('task_starts') or []
        return sum(1 for ts in starts if isinstance(ts, (int, float)) and 0 <= now - ts <= TPH_WINDOW_SEC)

    def metrics(self):
        data = self._load()
        return {
            'counters': dict(data.get('counters') or {}),
            'auto_loop_tasks_per_hour': self._tasks_per_hour(data),
            'limits': {'max_tasks': DEFAULT_MAX_TASKS, 'max_hours': DEFAULT_MAX_HOURS,
                       'max_tasks_per_hour': DEFAULT_MAX_TASKS_PER_HOUR},
            'global_kill': bool(data.get('global_kill')),
        }

    def status(self):
        data = self._load()
        cycles = list(data['cycles'].values())
        active = [c['cycle_id'] for c in cycles if c.get('status') == 'running']
        return {'cycles_total': len(cycles), 'active': active, 'max_cycles': MAX_CYCLES,
                'checkpoints': len(_ckpt.list_checkpoints(base_dir=self._base)),
                'metrics': self.metrics(), 'statuses': list(STATUSES)}

    # ------------------------------------------------------------- planning

    def _plan(self, task, cap):
        if self._planner is not None:
            try:
                raw = self._planner(task)
                if isinstance(raw, list):
                    items = [str(x).strip()[:500] for x in raw if str(x).strip()]
                else:
                    items = parse_str_array(raw, cap)
                if items:
                    return items[:cap]
            except Exception:
                pass
        try:
            fn = self._llm or _default_llm
            items = parse_str_array(fn(_PLAN_PROMPT % (cap, str(task)[:2000])), cap)
            if items:
                return items
        except Exception:
            pass
        return _split_sentences(task, cap)

    # ------------------------------------------------------------- kill-switch / limits

    def _killed(self, cycle, data):
        if cycle.get('kill_switch'):
            return True
        if data.get('global_kill'):
            return True
        ev = self._kill_events.get(cycle['cycle_id'])
        return bool(ev is not None and ev.is_set())

    def _limits_hit(self, cycle, data):
        lim = cycle.get('limits') or {}
        executed = int(cycle.get('counters', {}).get('tasks_done') or 0) + \
            int(cycle.get('counters', {}).get('tasks_failed') or 0)
        if executed >= int(lim.get('max_tasks') or DEFAULT_MAX_TASKS):
            return True, 'max_tasks'
        started = float(cycle.get('started_ts') or self._now())
        if (self._now() - started) / 3600.0 >= float(lim.get('max_hours') or DEFAULT_MAX_HOURS):
            return True, 'max_hours'
        if self._tasks_per_hour(data) >= int(lim.get('max_tasks_per_hour') or DEFAULT_MAX_TASKS_PER_HOUR):
            return True, 'max_tasks_per_hour'
        return False, ''

    def _task_started(self, data):
        now = self._now()
        starts = data.setdefault('task_starts', [])
        starts.append(now)
        if len(starts) > MAX_TASK_STARTS:
            del starts[: len(starts) - MAX_TASK_STARTS]
        data['counters']['tasks_total'] = int(data['counters'].get('tasks_total') or 0) + 1
        tph = self._tasks_per_hour(data)
        _obs.inc('auto_loop.tasks')
        _obs.gauge('auto_loop_tasks_per_hour', tph)
        return tph

    def _finalize(self, cycle, data, status, error):
        prev = cycle.get('status')
        cycle['status'] = status
        cycle['step'] = 'done' if status == 'done' else cycle.get('step')
        cycle['error'] = str(error or '')[:500]
        cycle['finished_at'] = time.strftime('%Y-%m-%dT%H:%M:%S')
        if prev == 'running':
            key = {'done': 'cycles_done', 'failed': 'cycles_failed', 'killed': 'cycles_killed',
                   'limit_reached': 'cycles_limit'}.get(status)
            if key:
                data['counters'][key] = int(data['counters'].get(key) or 0) + 1
        self._checkpoint(cycle, data)
        kind = {'done': 'vibe.auto.done', 'failed': 'vibe.auto.failed', 'killed': 'vibe.auto.kill',
                'limit_reached': 'vibe.auto.limit'}.get(status, 'vibe.auto.done')
        self._journal({'kind': kind, 'cycle_id': cycle['cycle_id'], 'status': status,
                       'error': cycle['error'][:200]})
        _obs.inc('auto_loop.cycles_' + status)
        _obs.emit(kind, 'auto cycle %s -> %s%s' % (cycle['cycle_id'][:12], status,
                                                     (': ' + cycle['error'][:120]) if cycle['error'] else ''),
                  level='warning' if status in ('failed', 'killed', 'limit_reached') else 'info',
                  cycle_id=cycle['cycle_id'], status=status)

    # ------------------------------------------------------------- council (R-057, только вызов)

    def _run_council(self, cycle, subtask, fail_result):
        question = _COUNCIL_QUESTION % (str(subtask.get('task') or '')[:1000],
                                         str((fail_result or {}).get('error') or (fail_result or {}).get('code') or '')[:500])
        fn = self._council_fn or _default_council_fn
        try:
            raw = fn(question, {'cycle_id': cycle['cycle_id'], 'step': subtask.get('index'),
                                'task': subtask.get('task')})
        except Exception as e:
            raw = {'verdict': 'council unavailable: %s' % str(e)[:200], 'action': 'retry'}
        if isinstance(raw, str):
            raw = {'verdict': raw}
        verdict = str((raw or {}).get('verdict') or '')[:2000]
        action = 'abort' if _ABORT_RE.search(verdict) else 'retry'
        self._journal({'kind': 'vibe.auto.council', 'cycle_id': cycle['cycle_id'],
                       'step': subtask.get('index'), 'action': action, 'verdict': verdict[:500]})
        _obs.emit('vibe.auto.council', 'council step=%s action=%s' % (subtask.get('index'), action),
                  cycle_id=cycle['cycle_id'], action=action)
        return {'verdict': verdict, 'action': action, 'raw': redact_obj(raw)}

    # ------------------------------------------------------------- execution

    def _execute(self, cycle, data, confirmation_token=None):
        vloop = self._vibe_loop()
        plan = cycle['plan']
        i = cycle['current']
        if 0 <= i < len(plan) and plan[i].get('status') == 'done':
            i += 1
        while i < len(plan):
            if self._killed(cycle, data):
                self._finalize(cycle, data, 'killed', 'kill-switch')
                return {'success': False, 'code': 'killed', 'cycle': self._public(cycle)}
            hit, reason = self._limits_hit(cycle, data)
            if hit:
                self._finalize(cycle, data, 'limit_reached', reason)
                return {'success': False, 'code': 'limit_reached', 'reason': reason,
                        'cycle': self._public(cycle)}
            subtask = plan[i]
            cycle['current'] = i
            cycle['step'] = 'execute'
            subtask['status'] = 'running'
            self._checkpoint(cycle, data)
            tph = self._task_started(data)
            self._journal({'kind': 'vibe.auto.task', 'cycle_id': cycle['cycle_id'], 'step': i,
                           'task': str(subtask.get('task') or '')[:300], 'tasks_per_hour': tph})
            try:
                if subtask.get('run_id'):
                    r = vloop.resume(subtask['run_id'], confirmation_token=confirmation_token)
                else:
                    r = vloop.run(subtask['task'], mode=cycle.get('mode') or 'single',
                                  apply=bool(cycle.get('apply')),
                                  max_iterations=cycle.get('max_iterations'),
                                  confirmation_token=confirmation_token)
            except Exception as e:
                r = {'success': False, 'code': 'internal_error', 'error': str(e)[:300]}
            r = r or {}
            run = r.get('run') or {}
            if run.get('run_id'):
                subtask['run_id'] = run['run_id']
            if r.get('code') == 'confirmation_required':
                subtask['status'] = 'awaiting_confirmation'
                subtask['error'] = str(r.get('error') or '')[:300]
                cycle['counters']['confirmations_required'] = \
                    int(cycle['counters'].get('confirmations_required') or 0) + 1
                data['counters']['confirmations_required'] = \
                    int(data['counters'].get('confirmations_required') or 0) + 1
                cycle['status'] = 'awaiting_confirmation'
                cycle['step'] = 'apply'
                self._checkpoint(cycle, data)
                self._journal({'kind': 'vibe.auto.confirmation_required', 'cycle_id': cycle['cycle_id'],
                               'step': i, 'run_id': subtask.get('run_id')})
                _obs.emit('vibe.auto.confirm', 'CRITICAL step %s awaiting single-use token' % i,
                          level='warning', cycle_id=cycle['cycle_id'], run_id=subtask.get('run_id'))
                return {'success': False, 'code': 'confirmation_required', 'run_id': subtask.get('run_id'),
                        'cycle': self._public(cycle)}
            if r.get('success') and run.get('status') in ('preview_ready', 'applied'):
                subtask['status'] = 'done'
                cycle['counters']['tasks_done'] = int(cycle['counters'].get('tasks_done') or 0) + 1
                data['counters']['tasks_done'] = int(data['counters'].get('tasks_done') or 0) + 1
                cycle['step'] = 'self_check'
                self._checkpoint(cycle, data)
                self._journal({'kind': 'vibe.auto.step', 'cycle_id': cycle['cycle_id'], 'step': i,
                               'run_id': subtask.get('run_id'), 'status': 'done',
                               'run_status': run.get('status')})
                _obs.inc('auto_loop.tasks_done')
                i += 1
                continue
            cycle['step'] = 'council'
            self._checkpoint(cycle, data)
            retried = False
            if cycle.get('council'):
                cres = self._run_council(cycle, subtask, r)
                cycle['counters']['council_calls'] = int(cycle['counters'].get('council_calls') or 0) + 1
                data['counters']['council_calls'] = int(data['counters'].get('council_calls') or 0) + 1
                if cres.get('action') == 'abort':
                    subtask['status'] = 'failed'
                    subtask['error'] = ('council abort: ' + cres.get('verdict', ''))[:300]
                    cycle['counters']['tasks_failed'] = int(cycle['counters'].get('tasks_failed') or 0) + 1
                    data['counters']['tasks_failed'] = int(data['counters'].get('tasks_failed') or 0) + 1
                    self._finalize(cycle, data, 'failed', subtask['error'])
                    return {'success': False, 'code': 'council_abort', 'cycle': self._public(cycle)}
                try:
                    r2 = vloop.run(subtask['task'], mode=cycle.get('mode') or 'single',
                                   apply=bool(cycle.get('apply')),
                                   max_iterations=cycle.get('max_iterations'),
                                   confirmation_token=confirmation_token)
                except Exception as e:
                    r2 = {'success': False, 'code': 'internal_error', 'error': str(e)[:300]}
                r2 = r2 or {}
                run2 = r2.get('run') or {}
                if run2.get('run_id'):
                    subtask['run_id'] = run2['run_id']
                if r2.get('code') == 'confirmation_required':
                    subtask['status'] = 'awaiting_confirmation'
                    subtask['error'] = str(r2.get('error') or '')[:300]
                    cycle['counters']['confirmations_required'] = \
                        int(cycle['counters'].get('confirmations_required') or 0) + 1
                    data['counters']['confirmations_required'] = \
                        int(data['counters'].get('confirmations_required') or 0) + 1
                    cycle['status'] = 'awaiting_confirmation'
                    cycle['step'] = 'apply'
                    self._checkpoint(cycle, data)
                    return {'success': False, 'code': 'confirmation_required',
                            'run_id': subtask.get('run_id'), 'cycle': self._public(cycle)}
                if r2.get('success') and run2.get('status') in ('preview_ready', 'applied'):
                    subtask['status'] = 'done'
                    cycle['counters']['tasks_done'] = int(cycle['counters'].get('tasks_done') or 0) + 1
                    data['counters']['tasks_done'] = int(data['counters'].get('tasks_done') or 0) + 1
                    retried = True
                else:
                    subtask['error'] = str(r2.get('error') or r.get('error') or 'failed')[:300]
            if not retried and subtask['status'] != 'done':
                subtask['status'] = 'failed'
                if not subtask.get('error'):
                    subtask['error'] = str(r.get('error') or r.get('code') or 'failed')[:300]
            if subtask['status'] == 'failed':
                cycle['counters']['tasks_failed'] = int(cycle['counters'].get('tasks_failed') or 0) + 1
                data['counters']['tasks_failed'] = int(data['counters'].get('tasks_failed') or 0) + 1
            cycle['step'] = 'execute'
            self._checkpoint(cycle, data)
            self._journal({'kind': 'vibe.auto.step', 'cycle_id': cycle['cycle_id'], 'step': i,
                           'run_id': subtask.get('run_id'), 'status': subtask['status'],
                           'error': (subtask.get('error') or '')[:200]})
            _obs.inc('auto_loop.tasks_failed' if subtask['status'] == 'failed' else 'auto_loop.tasks_done')
            i += 1
        failed = [s.get('index') for s in plan if s.get('status') == 'failed']
        if failed:
            self._finalize(cycle, data, 'failed', 'failed steps: %s' % failed)
            return {'success': False, 'code': 'steps_failed', 'failed_steps': failed,
                    'cycle': self._public(cycle)}
        self._finalize(cycle, data, 'done', '')
        return {'success': True, 'cycle': self._public(cycle)}

    # ------------------------------------------------------------- public API

    def start(self, task, mode='single', apply=False, max_tasks=None, max_hours=None,
              max_tasks_per_hour=None, council=False, background=False, max_iterations=None,
              confirmation_token=None):
        """Старт автономного цикла. -> {'success', 'cycle'} (cycle в running/awaiting_confirmation/done/...)."""
        text = str(task or '').strip()
        if not text:
            return {'success': False, 'code': 'empty_request', 'error': 'пустая задача'}
        if mode not in MODES:
            return {'success': False, 'code': 'bad_mode', 'error': 'mode must be one of %s' % (MODES,)}
        try:
            mt = max(1, min(int(max_tasks or DEFAULT_MAX_TASKS), MAX_TASKS_CAP))
        except (TypeError, ValueError):
            mt = DEFAULT_MAX_TASKS
        try:
            mh = max(0.01, min(float(max_hours or DEFAULT_MAX_HOURS), MAX_HOURS_CAP))
        except (TypeError, ValueError):
            mh = DEFAULT_MAX_HOURS
        try:
            mtph = max(1, min(int(max_tasks_per_hour or DEFAULT_MAX_TASKS_PER_HOUR), MAX_TPH_CAP))
        except (TypeError, ValueError):
            mtph = DEFAULT_MAX_TASKS_PER_HOUR
        data = self._load()
        with self._lock:
            if len(data['cycles']) >= MAX_CYCLES:
                oldest = sorted(data['cycles'].values(), key=lambda c: c.get('created_at', ''))
                for c in oldest[: len(data['cycles']) - MAX_CYCLES + 1]:
                    data['cycles'].pop(c['cycle_id'], None)
            data['global_kill'] = False
            now = self._now()
            cycle = {
                'cycle_id': new_run_id(), 'task': text[:4000], 'mode': mode, 'apply': bool(apply),
                'council': bool(council), 'status': 'running', 'step': 'plan',
                'plan': [], 'current': 0,
                'limits': {'max_tasks': mt, 'max_hours': mh, 'max_tasks_per_hour': mtph},
                'counters': {'tasks_done': 0, 'tasks_failed': 0, 'council_calls': 0,
                             'confirmations_required': 0},
                'kill_switch': False, 'max_iterations': max(1, int(max_iterations or 3)),
                'error': '', 'started_ts': now,
                'created_at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'updated_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
                'finished_at': '',
            }
            data['cycles'][cycle['cycle_id']] = cycle
            data['counters']['cycles_total'] = int(data['counters'].get('cycles_total') or 0) + 1
            self._checkpoint(cycle, data)
        self._journal({'kind': 'vibe.auto.start', 'cycle_id': cycle['cycle_id'], 'mode': mode,
                       'apply': bool(apply), 'council': bool(council), 'task': text[:500],
                       'limits': cycle['limits']})
        _obs.inc('auto_loop.cycles')
        _obs.emit('vibe.auto.start', 'auto cycle %s mode=%s apply=%s' % (cycle['cycle_id'][:12], mode, bool(apply)),
                  cycle_id=cycle['cycle_id'], mode=mode)
        plan = self._plan(text, self.max_plan)
        if not plan:
            plan = [text[:500]]
        with self._lock:
            data = self._load()
            cycle = data['cycles'][cycle['cycle_id']]
            cycle['plan'] = [{'index': i, 'task': t, 'status': 'pending'} for i, t in enumerate(plan)]
            cycle['step'] = 'plan'
            self._checkpoint(cycle, data)
        self._journal({'kind': 'vibe.auto.plan', 'cycle_id': cycle['cycle_id'],
                       'plan': [p['task'][:200] for p in cycle['plan']]})
        if background:
            ev = threading.Event()
            self._kill_events[cycle['cycle_id']] = ev
            th = threading.Thread(target=self._bg, args=(cycle['cycle_id'], confirmation_token),
                                  daemon=True, name='vibe-auto-' + cycle['cycle_id'][:12])
            self._threads[cycle['cycle_id']] = th
            th.start()
            return {'success': True, 'background': True, 'cycle': self._public(self.get_cycle(cycle['cycle_id']))}
        return self._execute(cycle, data, confirmation_token)

    def _bg(self, cycle_id, confirmation_token):
        try:
            data = self._load()
            cycle = data['cycles'].get(cycle_id)
            if cycle is not None:
                self._execute(cycle, data, confirmation_token)
        except Exception as e:
            try:
                data = self._load()
                cycle = data['cycles'].get(cycle_id)
                if cycle is not None and cycle.get('status') == 'running':
                    self._finalize(cycle, data, 'failed', str(e)[:300])
            except Exception:
                pass
        finally:
            self._threads.pop(cycle_id, None)
            self._kill_events.pop(cycle_id, None)

    def stop(self, cycle_id):
        """Kill-switch цикла: persisted флаг + in-memory event; исполняющий поток остановится между шагами."""
        data = self._load()
        cycle = data['cycles'].get(str(cycle_id or ''))
        if cycle is None:
            return {'success': False, 'code': 'not_found', 'error': 'cycle not found: %s' % cycle_id}
        if cycle.get('status') in ('done', 'killed'):
            return {'success': False, 'code': 'bad_status',
                    'error': 'cannot stop cycle in status %s' % cycle.get('status')}
        with self._lock:
            cycle['kill_switch'] = True
            ev = self._kill_events.get(cycle['cycle_id'])
            if ev is not None:
                ev.set()
            if cycle.get('status') == 'running' and cycle['cycle_id'] not in self._threads:
                cycle['status'] = 'killed'
                cycle['finished_at'] = time.strftime('%Y-%m-%dT%H:%M:%S')
                data['counters']['cycles_killed'] = int(data['counters'].get('cycles_killed') or 0) + 1
            self._checkpoint(cycle, data)
        self._journal({'kind': 'vibe.auto.kill', 'cycle_id': cycle['cycle_id'],
                       'status': cycle.get('status')})
        _obs.inc('auto_loop.killed')
        _obs.emit('vibe.auto.kill', 'kill-switch on cycle %s' % cycle['cycle_id'][:12],
                  level='warning', cycle_id=cycle['cycle_id'])
        return {'success': True, 'cycle': self._public(cycle)}

    def kill_all(self):
        """Глобальный kill-switch: все running-циклы помечаются и останавливаются между шагами."""
        data = self._load()
        data['global_kill'] = True
        killed = 0
        with self._lock:
            for cid, cycle in data['cycles'].items():
                if cycle.get('status') == 'running':
                    cycle['kill_switch'] = True
                    ev = self._kill_events.get(cid)
                    if ev is not None:
                        ev.set()
                    killed += 1
                    if cid not in self._threads:
                        cycle['status'] = 'killed'
                        cycle['finished_at'] = time.strftime('%Y-%m-%dT%H:%M:%S')
                        data['counters']['cycles_killed'] = int(data['counters'].get('cycles_killed') or 0) + 1
            self._save(data)
        self._journal({'kind': 'vibe.auto.kill_all', 'cycles': killed})
        _obs.inc('auto_loop.killed', max(1, killed))
        _obs.emit('vibe.auto.kill_all', 'global kill-switch, cycles marked: %d' % killed, level='warning')
        return {'success': True, 'killed': killed}

    def resume(self, cycle_id, confirmation_token=None):
        """Resume после kill -9: читает последний checkpoint с диска (fail closed) и продолжает цикл
        с последней контрольной точки. CRITICAL-шаг без валидного single-use token НЕ выполняется."""
        try:
            cp = _ckpt.load_checkpoint(cycle_id, base_dir=self._base)
        except (RuntimeError, ValueError) as e:
            return {'success': False, 'code': 'checkpoint_unreadable', 'error': str(e)}
        data = self._load()
        cycle = data['cycles'].get(str(cycle_id or ''))
        restored = False
        if cycle is None and cp is not None:
            cand = dict((cp.get('state') or {}).get('cycle') or {})
            if cand.get('cycle_id') == str(cycle_id or ''):
                cycle = cand
                with self._lock:
                    data['cycles'][cycle['cycle_id']] = cycle
                    self._save(data)
                restored = True
        if cycle is None:
            return {'success': False, 'code': 'not_found', 'error': 'cycle not found: %s' % cycle_id}
        if cycle.get('status') not in ('running', 'awaiting_confirmation'):
            return {'success': False, 'code': 'bad_status',
                    'error': 'cannot resume cycle in status %s' % cycle.get('status')}
        was_awaiting = cycle.get('status') == 'awaiting_confirmation'
        if was_awaiting and not confirmation_token:
            return {'success': False, 'code': 'confirmation_required',
                    'error': 'CRITICAL step requires single-use confirmation token',
                    'cycle': self._public(cycle)}
        from_step = cycle.get('step')
        with self._lock:
            cycle['status'] = 'running'
            cycle['step'] = 'resume'
            cycle['error'] = ''
            self._checkpoint(cycle, data)
        self._journal({'kind': 'vibe.auto.resume', 'cycle_id': cycle['cycle_id'], 'from_step': from_step,
                       'checkpoint_step': (cp or {}).get('step'), 'restored_from_checkpoint': restored})
        if was_awaiting and confirmation_token:
            plan = cycle.get('plan') or []
            i = int(cycle.get('current') or 0)
            subtask = plan[i] if 0 <= i < len(plan) else None
            run_id = (subtask or {}).get('run_id')
            if run_id:
                r = self._vibe_loop().apply_run(run_id, confirmation_token=confirmation_token)
                if not r.get('success'):
                    with self._lock:
                        cycle['status'] = 'awaiting_confirmation'
                        cycle['step'] = 'apply'
                        self._checkpoint(cycle, data)
                    self._journal({'kind': 'vibe.auto.resume_rejected', 'cycle_id': cycle['cycle_id'],
                                   'run_id': run_id, 'code': r.get('code')})
                    return {'success': False, 'code': r.get('code') or 'confirmation_invalid',
                            'error': r.get('error'), 'cycle': self._public(cycle)}
                subtask['status'] = 'done'
                cycle['counters']['tasks_done'] = int(cycle['counters'].get('tasks_done') or 0) + 1
                data['counters']['tasks_done'] = int(data['counters'].get('tasks_done') or 0) + 1
                cycle['current'] = i + 1
                with self._lock:
                    self._checkpoint(cycle, data)
        return self._execute(cycle, data, confirmation_token)


_AUTO = None
_AUTO_LOCK = threading.Lock()


def get_auto_loop():
    """Lazy singleton (как core.vibe.loop.get_vibe_loop); тесты — через set_auto_loop()."""
    global _AUTO
    with _AUTO_LOCK:
        if _AUTO is None:
            _AUTO = AutoLoop()
        return _AUTO


def set_auto_loop(auto):
    global _AUTO
    with _AUTO_LOCK:
        _AUTO = auto


__all__ = ['AUTO_DIR', 'MAX_CYCLES', 'STATUSES', 'AutoLoop', 'get_auto_loop', 'set_auto_loop',
           'parse_str_array', 'DEFAULT_MAX_TASKS', 'DEFAULT_MAX_HOURS', 'DEFAULT_MAX_TASKS_PER_HOUR']
