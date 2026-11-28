# -*- coding: utf-8 -*-
"""api.routes_failover — lane4 FAILOVER (issue #109, R-052/R-053): failover-цепочка local -> cloud free -> cloud paid.

Read-only: GET /api/failover/status, /api/failover/explain (router explain — куда и почему уйдёт запрос),
/api/failover/metrics, /api/failover/journal.
Mutating (POST, guard: глобальный local_origin_guard в main.py + локальная проверка как в routes_voice):
/api/failover/simulate (fake-провайдер: 429/timeout/abort/5xx — демонстрация строгого 429-only),
/api/failover/run (live через agent_engine, read-only, URL — через guards.validate_url),
/api/failover/paid-consent (cloud paid — ТОЛЬКО явный opt-in, по умолчанию ВЫКЛ),
/api/failover/reset-breakers.
Все ответы — JSONResponse({'success': ...}); метрики router.* и события — в core/obs (OBS-01),
correlation ID — из X-Correlation-ID; journal — data/router/journal.jsonl (redaction SEC-02).
"""
import asyncio
import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core import obs as _obs
from core.router import failover as _fo
from core.router.triggers import ProviderError
from .shared import GuardRejected, check_local_browser_request

router = APIRouter()


def _guard(request):
    """Локальная проверка mutating-запроса (как routes_voice._guard); глобальный middleware — в main.py."""
    if request is not None:
        try:
            check_local_browser_request(request, require_origin=True)
        except GuardRejected as e:
            return JSONResponse({'success': False, 'error': str(e), 'code': e.code}, status_code=e.status)
    return None


def _cid(request):
    cid = _obs.correlation_from_request(request)
    _obs.bind_correlation_id(cid)
    return cid


def _parse_task(raw):
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            v = json.loads(raw)
            return v if isinstance(v, dict) else {'q': raw}
        except ValueError:
            return {'q': raw[:200]}
    return {}


def _script_call(script):
    """Fake-провайдер по script: [{status|kind, message, headers, text}...]; дальше — ok. Для simulate/тестов."""
    steps = list(script or [])
    idx = {'i': 0}

    def call(hop, task):
        i = idx['i']
        idx['i'] = i + 1
        step = steps[i] if i < len(steps) else {'status': 200, 'text': 'ok'}
        if not isinstance(step, dict):
            step = {'status': 200, 'text': 'ok'}
        kind = str(step.get('kind') or '')
        if kind == 'timeout':
            raise ProviderError(str(step.get('message') or 'timeout'), kind='timeout')
        if kind in ('abort', 'connection', 'conn_reset'):
            raise ProviderError(str(step.get('message') or 'connection aborted'), kind='abort')
        if kind == 'context_overflow':
            raise ProviderError(str(step.get('message') or 'context overflow'), kind='context_overflow')
        status = step.get('status')
        try:
            status = int(status) if status is not None else 200
        except (TypeError, ValueError):
            status = 200
        if status >= 400:
            raise ProviderError(str(step.get('message') or ('HTTP %d' % status)), status_code=status,
                                kind='http', headers=step.get('headers') or {})
        return str(step.get('text') or 'ok')

    return call


def _live_call(hop, task):
    """Live-вызов через agent_engine (read-only; файл не меняется). URL — через guards.validate_url (SSRF SEC-01),
    ключ — env/OS credential store (resolve_api_key). HTTP 429 -> ProviderError(status_code=429) — триггер R-053."""
    from .shared import get_engine
    eng = get_engine()
    if eng is None:
        raise ProviderError('engine not loaded', kind='unknown')
    prompt = str(task.get('prompt') or '')
    if not prompt.strip():
        raise ProviderError('empty prompt', kind='unknown')
    import agent_engine as _ae
    meta = (_ae.PROVIDER_PROTOCOL_META or {}).get(hop.get('provider'), {})
    base = meta.get('base_url') or meta.get('default_url') or ''
    if base:
        ok, why = _fo.guarded_base_url(base)
        if not ok:
            raise ProviderError('URL отклонён SSRF-gate: ' + why, kind='ssrf')
    cand = {'provider': hop.get('provider'), 'model': hop.get('model'),
            'name': '%s: %s' % (hop.get('provider'), hop.get('model'))}
    messages = [{'role': 'user', 'content': prompt}]
    try:
        return asyncio.run(eng._query_model(cand, messages))
    except ProviderError:
        raise
    except Exception as e:
        code = getattr(e, 'status_code', None)
        if code is None:
            code = getattr(getattr(e, 'response', None), 'status_code', None)
        headers = getattr(e, 'headers', None) or getattr(getattr(e, 'response', None), 'headers', None)
        if code is not None:
            raise ProviderError(str(e)[:300], status_code=int(code), kind='http', headers=dict(headers or {}))
        raise ProviderError(str(e)[:300], kind='abort')


@router.get('/api/failover/status')
def s_failover_status(request: Request):
    """Read-only: config (redacted), consent (paid opt-in), цепочка hops + breaker states, quota (lane4 ROUTER), ресурсы."""
    cid = _cid(request)
    r = _fo.get_router().status(correlation_id=cid)
    r['success'] = True
    r['resources'] = _obs.sample_resources()
    _obs.emit('api.failover.status', 'read failover status', correlation_id=cid, path='/api/failover/status')
    return JSONResponse(r)


@router.get('/api/failover/explain')
def s_failover_explain(request: Request, task: str = '', q: str = ''):
    """R-053 приёмка: router explain — куда уйдёт запрос и почему (цепочка, reason, breaker, quota, политика 429-only)."""
    cid = _cid(request)
    t = _parse_task(task or q)
    r = _fo.get_router().explain(t, correlation_id=cid)
    r['success'] = True
    _obs.emit('api.failover.explain', 'router explain', correlation_id=cid, path='/api/failover/explain')
    return JSONResponse(r)


@router.get('/api/failover/metrics')
def s_failover_metrics(request: Request, limit: int = 100):
    """Read-only: router.* counters/gauges + последние router-события (OBS-01) + цели (max_hops/cooldown/429-only)."""
    cid = _cid(request)
    snap = _obs.snapshot_metrics()
    counters = {k: v for k, v in snap.get('counters', {}).items() if k.startswith('router.')}
    gauges = {k: v for k, v in snap.get('gauges', {}).items() if k.startswith('router.')}
    events = _obs.query(limit=limit, search='router')
    cfg = _fo.load_config()
    _obs.emit('api.failover.metrics', 'read failover metrics', correlation_id=cid, path='/api/failover/metrics')
    return JSONResponse({
        'success': True,
        'correlation_id': cid,
        'counters': counters,
        'gauges': gauges,
        'events': events,
        'resources': snap.get('resources'),
        'targets': {'switch_trigger': 'quota_429_only', 'max_hops': cfg['max_hops'], 'cooldown_sec': cfg['cooldown_sec']},
    })


@router.get('/api/failover/journal')
def s_failover_journal(request: Request, limit: int = 50):
    """Read-only: журнал переключений (data/router/journal.jsonl, уже redacted при записи)."""
    cid = _cid(request)
    _obs.emit('api.failover.journal', 'read failover journal', correlation_id=cid, path='/api/failover/journal')
    return JSONResponse({'success': True, 'correlation_id': cid, 'journal': _fo.journal_read(limit=limit)})


@router.post('/api/failover/simulate')
def s_failover_simulate(payload: dict, request: Request = None):
    """R-052/R-053 демо + тесты: прогон цепочки через fake-провайдер по script (429/timeout/abort/5xx).

    Переключение произойдёт ТОЛЬКО на 429; timeout/abort/5xx — no_switch (видно в attempts/journal)."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    task = _parse_task(payload.get('task'))
    task.setdefault('q', str(payload.get('prompt') or ''))
    script = payload.get('script')
    if not isinstance(script, list):
        script = []
    r = _fo.get_router().run(task, call=_script_call(script), correlation_id=cid)
    r['correlation_id'] = cid
    r['mode'] = 'simulate'
    _obs.emit('api.failover.simulate', 'simulate failover chain', correlation_id=cid, success=r.get('success'),
              hops_used=r.get('hops_used'), trigger=(r.get('attempts') or [{}])[-1].get('trigger') if r.get('attempts') else None)
    return JSONResponse(r)


@router.post('/api/failover/run')
def s_failover_run(payload: dict, request: Request = None):
    """Live: прогон prompt по failover-цепочке через agent_engine (read-only). Переключение — только 429."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    prompt = str(payload.get('prompt') or '')
    if not prompt.strip():
        return JSONResponse({'success': False, 'code': 'empty_prompt', 'error': 'prompt обязателен'}, status_code=400)
    task = _parse_task(payload.get('task'))
    task['prompt'] = prompt
    r = _fo.get_router().run(task, call=_live_call, correlation_id=cid)
    r['correlation_id'] = cid
    r['mode'] = 'live'
    _obs.emit('api.failover.run', 'live failover run', correlation_id=cid, success=r.get('success'),
              hops_used=r.get('hops_used'))
    return JSONResponse(r)


@router.post('/api/failover/paid-consent')
def s_failover_paid_consent(payload: dict, request: Request = None):
    """Cloud paid — строго opt-in (ADR-12/ADR-16: нет silent fallback на paid). По умолчанию ВЫКЛ.
    Запись в consent.json + config.paid_opt_in + journal + counter router.consent."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    enabled = bool(payload.get('enabled'))
    note = str(payload.get('note') or '')[:500]
    consent = _fo.set_consent(enabled, note, correlation_id=cid)
    return JSONResponse({'success': True, 'correlation_id': cid, 'consent': consent})


@router.post('/api/failover/reset-breakers')
def s_failover_reset_breakers(payload: dict, request: Request = None):
    """Сброс circuit breaker (всех или одного hop {provider, model}). Операция видна в journal + OBS."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    r = _fo.get_router()
    hop = payload.get('hop') if isinstance(payload.get('hop'), dict) else None
    r.breaker.reset(hop)
    _obs.inc('router.breaker.reset')
    _obs.emit('router.breaker.reset', 'circuit breaker сброшен', correlation_id=cid,
              hop=('%s:%s' % (hop.get('provider', ''), hop.get('model', ''))) if hop else 'all')
    _fo.journal_append({'kind': 'breaker_reset', 'correlation_id': cid,
                        'hop': ('%s:%s' % (hop.get('provider', ''), hop.get('model', ''))) if hop else 'all'})
    return JSONResponse({'success': True, 'correlation_id': cid, 'breakers': r.breaker.snapshot()})
