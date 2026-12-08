# -*- coding: utf-8 -*-
"""api.routes_agents — AI-задачи, SSE-стриминг, агенты, пайплайны, сборка контекста."""
import asyncio
import json
import os
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from patch_engine import safe_path, read_text
from .shared import BASE, LOG, get_engine, GuardRejected, check_local_browser_request
from core import obs
from core.agents import get_bus
from core.agents.council import stream_council as agents_stream_council
from core.plugins.confirmations import ConfirmationManager, ConfirmationError

router = APIRouter()

_CANCEL_CM = None


def _cancel_cm():
    """Single-use confirmation tokens для POST /api/agents/cancel (WRITE, TTL 15 мин)."""
    global _CANCEL_CM
    if _CANCEL_CM is None:
        _CANCEL_CM = ConfirmationManager(path=os.path.join(BASE, 'data', 'agents', 'cancel_confirmations.json'))
    return _CANCEL_CM


def _ledger_record_chat(provider, model, tokens=0, correlation_id=''):
    """R-171 (lane48, issue #197): usage в quota-ledger после chat-ответа. Fail-open: ledger не роняет запрос."""
    try:
        from core.quota import get_ledger
        get_ledger().record_usage(str(provider or ''), str(model or ''), tokens=int(tokens or 0), requests=1,
                                  correlation_id=correlation_id)
    except Exception:
        pass


@router.post('/api/task')
async def s_task(payload: dict):
    e = get_engine()
    if not e:
        return JSONResponse({'success': False, 'error': 'Engine not loaded'})
    try:
        prompt = payload.get('prompt', '')
        mode = payload.get('mode', 'fast')
        model = payload.get('model', '')
        provider = payload.get('provider', 'ollama')
        r = await e.run_task(prompt, mode=mode, model=model, provider=provider)
        if isinstance(r, dict) and r.get('success'):
            provs = r.get('providers') if isinstance(r.get('providers'), list) else []
            _ledger_record_chat((provs[0] if provs else None) or provider, r.get('model') or model,
                                tokens=r.get('tokens') or 0)
        return JSONResponse(r)
    except Exception as ex:
        return JSONResponse({'success': False, 'result': '', 'error': str(ex), 'providers': []})


@router.get('/api/agents/capabilities')
def s_agents_capabilities_get():
    """AI-01 (R-018): список capabilities Capability Gateway агента (built-in READ + plugin)."""
    e = get_engine()
    if not e:
        return JSONResponse({'success': False, 'error': 'Engine not loaded'}, status_code=503)
    return JSONResponse({'success': True, 'capabilities': e.list_capabilities()})


@router.post('/api/agents/capabilities/exec')
def s_agents_capabilities_exec(payload: dict):
    """AI-01 (R-018): структурированное действие (capability ID + schema-validated params).

    READ — auto; WRITE/CRITICAL — confirmation_required (single-use token TTL 15 мин)
    или выполнение с confirmation_token."""
    e = get_engine()
    if not e:
        return JSONResponse({'success': False, 'error': 'Engine not loaded'}, status_code=503)
    r = e.execute_capability(payload.get('capability', ''),
                             params=payload.get('params') or {},
                             confirmation_token=payload.get('confirmation_token') or None)
    return JSONResponse(r)


@router.get('/api/agents/capabilities/confirmations')
def s_agents_confirmations_get():
    e = get_engine()
    if not e:
        return JSONResponse({'success': False, 'error': 'Engine not loaded'}, status_code=503)
    return JSONResponse({'success': True, 'confirmations': e.gateway.pending_confirmations()})


@router.post('/api/agents/capabilities/confirmations/{cid}')
def s_agents_confirmation_decide(cid: str, payload: dict):
    e = get_engine()
    if not e:
        return JSONResponse({'success': False, 'error': 'Engine not loaded'}, status_code=503)
    r = e.decide_capability_confirmation(cid, bool(payload.get('approve')))
    return JSONResponse(r)
@router.get('/api/agents/runs')
def s_agents_runs(limit: int = 20):
    """AI-03 (R-020): read-only история запусков агента (council/judge/pipeline/stream) с provenance —
    кто/какая модель/какой prompt (sha256) и метриками TTFT."""
    e = get_engine()
    if not e:
        return JSONResponse({'success': False, 'error': 'Engine not loaded'}, status_code=503)
    try:
        limit = max(1, min(int(limit), 50))
    except (TypeError, ValueError):
        limit = 20
    return JSONResponse({'success': True, 'runs': e.run_metrics(limit=limit)})


@router.get('/api/agents/run/active')
def s_agents_run_active():
    """Wave 12 (R-186): read-only статус активного run — engine.last_run_context жив и не отменён."""
    e = get_engine()
    if not e:
        return JSONResponse({'success': False, 'error': 'Engine not loaded'}, status_code=503)
    ctx = getattr(e, 'last_run_context', None)
    active = bool(ctx is not None and not ctx.cancelled)
    return JSONResponse({'success': True, 'active': active})


@router.post('/api/agents/cancel')
async def s_agents_cancel(payload: dict, request: Request = None):
    """Wave 11 (R-185): отмена активного run — engine.last_run_context.cancellation.cancel().

    Mutating (WRITE): origin-guard + single-use confirmation token (TTL 15 мин, params-hash).
    Без token → 409 confirmation_required (+confirmation_id); валидный token → cancel → 200;
    повтор/невалидный → 403 confirmation_invalid. Нет активного run → 200 cancelled=false."""
    if request is not None:
        try:
            check_local_browser_request(request, require_origin=True)
        except GuardRejected as e:
            return JSONResponse({'success': False, 'error': str(e), 'code': e.code}, status_code=e.status)
    cid = obs.correlation_from_request(request) if request is not None else ''
    obs.bind_correlation_id(cid)
    e = get_engine()
    if not e:
        return JSONResponse({'success': False, 'error': 'Engine not loaded'}, status_code=503)
    body = payload if isinstance(payload, dict) else {}
    token = body.get('confirmation_token')
    cm = _cancel_cm()
    if not token:
        item = cm.create('api', 'agent.cancel', {}, 'WRITE', 'default')
        return JSONResponse({'success': False, 'code': 'confirmation_required', 'operation': 'agent.cancel',
                             'confirmation_id': item.get('id'), 'ttl_sec': item.get('expires_in'),
                             'correlation_id': cid}, status_code=409)
    try:
        cm.consume(token, 'api', 'agent.cancel', 'WRITE', 'default', {})
    except ConfirmationError as ex:
        obs.inc('agents.cancel.confirmation_invalid')
        return JSONResponse({'success': False, 'code': 'confirmation_invalid', 'error': str(ex),
                             'correlation_id': cid}, status_code=403)
    ctx = getattr(e, 'last_run_context', None)
    cancelled = False
    if ctx is not None and not ctx.cancelled:
        ctx.cancellation.cancel()
        cancelled = True
    obs.emit('api.agents.cancel', 'agent run cancel requested (cancelled=%s)' % cancelled,
             level='warning', correlation_id=cid, path='/api/agents/cancel')
    return JSONResponse({'success': True, 'cancelled': cancelled, 'correlation_id': cid})


@router.get('/api/agents/bootstrap-context')
def s_agents_bootstrap_context(docs: str = '', max_chars: int = 12000):
    """AI-04 (R-021): bootstrap-контекст агента (ROADMAP+HANDOFF из allowlist), read-only."""
    e = get_engine()
    if not e:
        return JSONResponse({'success': False, 'error': 'Engine not loaded'}, status_code=503)
    names = [d for d in (docs or '').split(',') if d.strip()] or None
    r = e.bootstrap_context(docs=names, max_chars=max(500, min(int(max_chars or 12000), 40000)))
    return JSONResponse({'success': True, **r})


AGENTS_FILE = os.path.join(BASE, 'agents.json')


@router.get('/api/agents')
def s_agents_get():
    if os.path.exists(AGENTS_FILE):
        try:
            with open(AGENTS_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, list):
                return JSONResponse({'success': True, 'agents': data})
        except Exception as e:
            return JSONResponse({'success': False, 'error': str(e), 'agents': None})
    return JSONResponse({'success': True, 'agents': None})


@router.post('/api/agents')
def s_agents_post(payload: dict):
    try:
        items = payload.get('agents')
        if not isinstance(items, list):
            return JSONResponse({'success': False, 'error': 'agents must be a list'})
        tmp = AGENTS_FILE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(items, f, indent=2, ensure_ascii=False)
        os.replace(tmp, AGENTS_FILE)
        return JSONResponse({'success': True})
    except Exception as e:
        return JSONResponse({'success': False, 'error': str(e)})


@router.post('/api/task/stream')
async def s_task_stream(payload: dict):
    e = get_engine()
    if not e:
        return JSONResponse({'success': False, 'error': 'Engine not loaded'}, status_code=503)
    prompt = payload.get('prompt', '')
    mode = payload.get('mode', 'fast')
    model = payload.get('model', '')
    provider = payload.get('provider', 'ollama')
    system_prompt = payload.get('system_prompt', '')

    async def event_gen():
        try:
            async for ev in e.stream_task(prompt, mode=mode, model=model, provider=provider, system_prompt=system_prompt):
                if isinstance(ev, dict) and ev.get('type') == 'meta':
                    _ledger_record_chat(ev.get('provider') or provider, ev.get('model') or model,
                                        tokens=ev.get('tokens') or 0)
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        except asyncio.CancelledError:
            return
        except Exception as ex:
            yield f"data: {json.dumps({'type': 'error', 'error': str(ex)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(event_gen(), media_type='text/event-stream')


PIPELINES_FILE = os.path.join(BASE, 'pipelines.json')


@router.get('/api/pipelines')
def s_pipelines_get():
    if os.path.exists(PIPELINES_FILE):
        try:
            with open(PIPELINES_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, list):
                return JSONResponse({'success': True, 'pipelines': data})
        except Exception as e:
            return JSONResponse({'success': False, 'error': str(e), 'pipelines': None})
    return JSONResponse({'success': True, 'pipelines': None})


@router.post('/api/pipelines')
def s_pipelines_post(payload: dict):
    try:
        items = payload.get('pipelines')
        if not isinstance(items, list):
            return JSONResponse({'success': False, 'error': 'pipelines must be a list'})
        tmp = PIPELINES_FILE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(items, f, indent=2, ensure_ascii=False)
        os.replace(tmp, PIPELINES_FILE)
        return JSONResponse({'success': True})
    except Exception as e:
        return JSONResponse({'success': False, 'error': str(e)})


@router.post('/api/task/council')
async def s_task_council(payload: dict):
    e = get_engine()
    if not e:
        return JSONResponse({'success': False, 'error': 'Engine not loaded'}, status_code=503)
    prompt = payload.get('prompt', '')
    agents = payload.get('agents') or []
    judge = payload.get('judge')

    async def event_gen():
        try:
            async for ev in e.stream_council(prompt, agents=agents, judge=judge):
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        except asyncio.CancelledError:
            return
        except Exception as ex:
            yield f"data: {json.dumps({'type': 'error', 'error': str(ex)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(event_gen(), media_type='text/event-stream')


@router.post('/api/task/pipeline')
async def s_task_pipeline(payload: dict):
    e = get_engine()
    if not e:
        return JSONResponse({'success': False, 'error': 'Engine not loaded'}, status_code=503)
    prompt = payload.get('prompt', '')
    steps = payload.get('steps') or []

    async def event_gen():
        try:
            async for ev in e.stream_pipeline(prompt, steps=steps):
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        except asyncio.CancelledError:
            return
        except Exception as ex:
            yield f"data: {json.dumps({'type': 'error', 'error': str(ex)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(event_gen(), media_type='text/event-stream')


@router.post('/api/context/build')
def s_context_build(payload: dict):
    files = payload.get('files') or []
    include_logs = bool(payload.get('include_logs'))
    code_issues = payload.get('code_issues') or []
    blocks = []
    attached = []
    total_chars = 0
    max_total = 36000

    for rel in files[:10]:
        rel_str = str(rel).strip()
        if not rel_str:
            continue
        fp = safe_path(rel_str)
        if fp and os.path.isfile(fp):
            try:
                txt = read_text(fp)
                if len(txt) > 12000:
                    txt = txt[:12000] + '\n... [обрезано по лимиту 12000 символов]'
                if total_chars + len(txt) > max_total:
                    break
                total_chars += len(txt)
                blocks.append(f'--- ФАЙЛ ПРОЕКТА: {rel_str} ---\n{txt}')
                attached.append(rel_str)
            except Exception:
                continue

    if include_logs and LOG:
        tail = LOG[-25:]
        log_lines = [f"[{x.get('time', '')}] [{x.get('level', '')}] {x.get('message', '')}" for x in tail]
        blocks.append('--- ПОСЛЕДНИЕ ЛОГИ ЯДРА ---\n' + '\n'.join(log_lines))

    if isinstance(code_issues, list) and len(code_issues) > 0:
        issue_lines = [
            f"- {it.get('file', '?')}:{it.get('line', '?')} — {it.get('title', '')}: {it.get('description', '')}"
            for it in code_issues[:15] if isinstance(it, dict)
        ]
        if issue_lines:
            blocks.append('--- ОТКРЫТЫЕ ЗАМЕЧАНИЯ В КОДЕ ---\n' + '\n'.join(issue_lines))

    return JSONResponse({
        'success': True,
        'context_text': '\n\n'.join(blocks),
        'attached_files': attached,
    })


# --- Lane6 COUNCIL (Phase D, issue #117): R-057 (AGENT-01) + R-059 (AGENT-03) ---

@router.get('/api/agents/events')
def s_agents_events(limit: int = 200, event: str = '', correlation_id: str = ''):
    """R-059 (AGENT-03): read-only live trace Event Bus — ring buffer + JSONL journal + stats.

    Все mutating endpoints — под origin-guard (SEC-01) через middleware в main.py; этот GET — read-only."""
    bus = get_bus()
    try:
        limit = max(1, min(int(limit), 1000))
    except (TypeError, ValueError):
        limit = 200
    ev = str(event or '').strip() or None
    cid = str(correlation_id or '').strip() or None
    return JSONResponse({
        'success': True,
        'events': bus.query(limit=limit, event=ev, correlation_id=cid),
        'journal': bus.journal_read(limit=limit, event=ev, correlation_id=cid),
        'stats': bus.stats(),
    })


@router.get('/api/agents/events/stream')
async def s_agents_events_stream(limit: int = 20, event: str = '', max_events: int = 0, max_wait_sec: float = 30.0):
    """R-059: SSE live trace Event Bus. Replay ring-хвоста (limit), затем live; close после max_events (0 — до disconnect/max_wait_sec)."""
    bus = get_bus()
    try:
        limit = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        limit = 20
    try:
        max_events = max(0, min(int(max_events), 1000))
    except (TypeError, ValueError):
        max_events = 0
    try:
        max_wait_sec = max(1.0, min(float(max_wait_sec), 300.0))
    except (TypeError, ValueError):
        max_wait_sec = 30.0
    pattern = str(event or '').strip() or '*'

    async def event_gen():
        sent = 0
        for rec in bus.query(limit=limit, event=None if pattern == '*' else pattern):
            if max_events and sent >= max_events:
                break
            yield f"data: {json.dumps(rec, ensure_ascii=False)}\n\n"
            sent += 1
        queue = asyncio.Queue()
        sub = bus.subscribe(pattern, lambda rec: queue.put_nowait(rec))
        start = time.monotonic()
        try:
            while True:
                if max_events and sent >= max_events:
                    break
                if time.monotonic() - start > max_wait_sec:
                    break
                try:
                    rec = await asyncio.wait_for(queue.get(), timeout=1.0)
                except asyncio.TimeoutError:
                    continue
                yield f"data: {json.dumps(rec, ensure_ascii=False)}\n\n"
                sent += 1
        except asyncio.CancelledError:
            return
        finally:
            bus.unsubscribe(sub)

    return StreamingResponse(event_gen(), media_type='text/event-stream')


@router.post('/api/agents/council')
async def s_agents_council(payload: dict):
    """R-057 (AGENT-01): Phase D council — SSE-стрим. Council-раунды на small локальной модели
    (core/router lookup, read-only), финальный вердикт judge — на large (cloud только как fallback
    по ADR-12 при quota 429). Provenance + события Event Bus (R-059)."""
    e = get_engine()
    if not e:
        return JSONResponse({'success': False, 'error': 'Engine not loaded'}, status_code=503)
    task = str(payload.get('task') or payload.get('prompt') or '')
    if not task.strip():
        return JSONResponse({'success': False, 'error': 'task required'}, status_code=400)
    agents = payload.get('agents') or []
    if not isinstance(agents, list) or not agents:
        return JSONResponse({'success': False, 'error': 'agents must be a non-empty list'}, status_code=400)
    judge_model = payload.get('judge_model') or payload.get('judge')
    if judge_model is None:
        try:
            j = e._get_judge_model()
            judge_model = {'name': j.get('name'), 'provider': j.get('provider'), 'model': j.get('model')}
        except Exception:
            judge_model = None
    try:
        rounds = max(1, min(int(payload.get('rounds') or 2), 4))
    except (TypeError, ValueError):
        rounds = 2

    async def query_fn(candidate, messages, timeout=120.0):
        return await e._query_model(candidate, messages, timeout=timeout)

    bus = get_bus()

    async def event_gen():
        try:
            async for ev in agents_stream_council(task, agents, judge_model=judge_model, rounds=rounds,
                                                  query_fn=query_fn, bus=bus):
                if ev.get('type') == 'meta':
                    prov = ev.get('provenance') or {}
                    judge = prov.get('judge') or {}
                    try:
                        e._record_run('council', judge.get('provider') or 'council',
                                      judge.get('model') or '', ev.get('elapsed_sec') or 0,
                                      ev.get('ttft_sec'), ev.get('tokens') or 0, ev.get('tps') or 0,
                                      provenance=prov)
                    except Exception:
                        pass
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        except asyncio.CancelledError:
            return
        except Exception as ex:
            yield f"data: {json.dumps({'type': 'error', 'error': str(ex)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(event_gen(), media_type='text/event-stream')
