# -*- coding: utf-8 -*-
"""api.routes_router — Lane4 ROUTER Phase C (issue #108): REST /api/router/* — R-050 (matrix), R-051 (quota).

- GET  /api/router/status          — сводка: matrix stats + quota по всем провайдерам + метрики (read-only).
- GET  /api/router/matrix          — модели: capabilities/VRAM/context/success-rate/avg latency (read-only).
- POST /api/router/lookup          — body: task {kind, context_tokens?, requires_vision?, requires_tools?} -> decision (≤ 5 мс).
- POST /api/router/result          — body: {task, provider, model, ok, latency_ms, tokens} -> record_result (auto-update success-rate).
- POST /api/router/sync            — body: {url?} -> probe локального сервера (fake-server в тестах) + sync из engine.
- GET  /api/router/quota           — remaining по всем провайдерам (read-only).
- GET  /api/router/quota/{provider}— remaining одного провайдера (read-only).
- POST /api/router/quota/consume   — body: {provider, tokens, cost_usd?} -> hard-stop семантика.
- POST /api/router/quota/headers   — body: {provider, headers} -> auto-refresh из rate-limit headers (ADR-16).
- POST /api/router/quota/reset     — body: {provider?} -> сброс state.
- GET  /api/router/tasks           — R-093: read-only типы задач (chat/vision/code/stt/tts/screen) + policy + overview (simulate per kind).
- POST /api/router/simulate        — R-093: read-only симуляция {task} -> decision + reason trace (state не меняется).

Регистрация — одна строка в api/__init__.py (ALL_ROUTERS); main.py монтирует все роутеры сам.
Mutating POST защищены глобальным local_origin_guard middleware (require_origin=True, SEC-01/R-014).
Секреты не принимаются и не отдаются (SEC-02); correlation ID — из X-Correlation-ID в core.obs.
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core import obs
from core.router import matrix as router_matrix
from core.router import quota as router_quota

router = APIRouter(prefix='/api/router')


def ok(**payload):
    return JSONResponse({'success': True, **payload})


def err(message, code='error', status=400, **extra):
    return JSONResponse({'success': False, 'error': message, 'code': code, **extra}, status_code=status)


async def _json(request: Request):
    try:
        body = await request.json()
        return body if isinstance(body, dict) else {}
    except Exception:
        return {}


def _bind(request: Request):
    try:
        return obs.bind_correlation_id(obs.correlation_from_request(request))
    except Exception:
        return ''


def _matrix():
    return router_matrix.get_matrix()


def _quota():
    return router_quota.get_quota_tracker()


# --- read-only ---

@router.get('/status')
def router_status(request: Request):
    """R-050+R-051 сводка: matrix stats (incl. local_model_utilization_rate), quota по провайдерам, VRAM."""
    _bind(request)
    m = _matrix()
    m.refresh_resources()
    q = _quota()
    try:
        metrics = obs.snapshot_metrics()
        router_metrics = {
            'counters': {k: v for k, v in metrics.get('counters', {}).items() if k.startswith('router.')},
            'gauges': {k: v for k, v in metrics.get('gauges', {}).items() if k.startswith('router.')},
        }
    except Exception:
        router_metrics = {'counters': {}, 'gauges': {}}
    return ok(matrix=m.stats(), quota=q.remaining_all(), metrics=router_metrics,
              resources={'vram': obs.sample_resources().get('vram')})


@router.get('/matrix')
def router_matrix_list(request: Request):
    """R-050: список моделей матрицы (read-only)."""
    _bind(request)
    m = _matrix()
    m.refresh_resources()
    return ok(models=m.list_models(), stats=m.stats())


@router.get('/tasks')
def router_tasks(request: Request):
    """R-093 (ROUTE-02): read-only — типы задач роутера + policy + overview (per-kind simulate, без записи state)."""
    _bind(request)
    m = _matrix()
    tasks = router_matrix.task_kinds()
    overview = []
    for info in tasks:
        sim = m.simulate({'kind': info['kind']})
        overview.append({'kind': info['kind'], 'label': info.get('label', ''),
                         'required_capabilities': info['required_capabilities'],
                         'decision': sim['decision']})
    return ok(tasks=tasks, policy=m.stats().get('policy', {}), overview=overview)


@router.post('/simulate')
async def router_simulate(request: Request):
    """R-093: read-only симуляция роутинга — body {task} -> decision + trace (scores + skipped why). State не меняется."""
    _bind(request)
    body = await _json(request)
    task = body.get('task') if isinstance(body.get('task'), dict) else body
    sim = _matrix().simulate(task)
    return ok(task=sim['task'], decision=sim['decision'], trace=sim['trace'], latency_ms=sim['latency_ms'])


@router.get('/route/default')
def router_route_default(request: Request, kind: str = 'chat'):
    """lane34 R-096: read-only — единая точка роутинга (envelope sse-v1 + decision + required caps + no-cloud флаг)."""
    from core.router import policy as rpol
    _bind(request)
    r = _matrix().route(rpol.apply_to_task({'kind': kind}))
    return ok(**r)


@router.get('/envelope')
def router_envelope_spec(request: Request):
    """lane34 R-096: read-only — спецификация единого SSE-envelope sse-v1."""
    from core.router.envelope import ENVELOPE, sse_line
    _bind(request)
    return ok(envelope=ENVELOPE, example=sse_line('router.decision', decision={'provider': 'ollama', 'model': 'x'}))


@router.get('/quota')
def router_quota_all(request: Request):
    """R-051: remaining по всем известным провайдерам (read-only)."""
    _bind(request)
    return ok(providers=_quota().remaining_all())


@router.get('/quota/{provider}')
def router_quota_one(provider: str, request: Request):
    _bind(request)
    return ok(provider=provider, remaining=_quota().remaining(provider))


@router.get('/policy')
def router_policy_get(request: Request):
    """lane37 R-118 read-only: текущая политика роутинга (data/router/policy.json)."""
    from core.router import policy as rpol
    _bind(request)
    return ok(policy=rpol.load_policy())


@router.post('/policy')
async def router_policy_set(request: Request):
    """lane37 R-118 mutating: merge-обновление политики (preferred_provider_by_kind, no_cloud, max_vram_gb)."""
    from core.router import policy as rpol
    _bind(request)
    body = await _json(request)
    r = rpol.save_policy(body if isinstance(body, dict) else {})
    return JSONResponse({'success': bool(r.get('success')), 'policy': r.get('policy'), 'error': r.get('error')},
                        status_code=200 if r.get('success') else 400)


@router.get('/profiles')
def router_profiles_list(request: Request):
    """lane49 R-172 read-only: 3 preseta (private/balanced/vibe_coding) + active profile + текущая policy (hot-reload по mtime)."""
    from core.router import profiles as rprof
    _bind(request)
    return ok(**rprof.list_profiles())


@router.post('/profile/select')
async def router_profile_select(request: Request):
    """
    lane49 R-172 mutating (глобальный local_origin_guard, require_origin=True): body {profile, confirmation_token?}.

    WRITE во internal state: без token → 409 confirmation_required + confirmation_id (single-use, TTL 15 мин);
    с валидным token → атомарная запись preset в data/router/policy.json + obs router.profile.selected.
    Невалидный preset → 400 fail-closed (state не меняется).
    """
    from core.router import profiles as rprof
    cid = _bind(request)
    body = await _json(request)
    r = rprof.select_profile(body.get('profile'), confirmation_token=body.get('confirmation_token') or None,
                             correlation_id=cid or None)
    code = r.get('code')
    status = 200 if r.get('success') else (
        400 if code == 'invalid_profile' else
        409 if code == 'confirmation_required' else
        422 if code == 'confirmation_invalid' else 500)
    return JSONResponse({'success': bool(r.get('success')), 'code': code, 'error': r.get('error'),
                         'confirmation_id': r.get('confirmation_id'), 'expires_in': r.get('expires_in'),
                         'profile': r.get('profile'), 'active': r.get('active'), 'policy': r.get('policy')},
                        status_code=status)


# --- mutating (global local_origin_guard, require_origin=True) ---

@router.post('/lookup')
async def router_lookup(request: Request):
    """R-050: decision для задачи. Не мутирует state (только метрика router.lookup)."""
    _bind(request)
    body = await _json(request)
    task = body.get('task') if isinstance(body.get('task'), dict) else body
    decision = _matrix().lookup(task)
    return ok(task=task, decision=decision)


@router.post('/result')
async def router_result(request: Request):
    """R-050: record_result — auto-update success-rate/attempts/latency в matrix (персистентно)."""
    _bind(request)
    body = await _json(request)
    task = body.get('task') if isinstance(body.get('task'), dict) else {}
    try:
        res = _matrix().record_result(
            task,
            model=str(body.get('model', '')),
            ok=bool(body.get('ok', False)),
            latency_ms=int(body.get('latency_ms') or 0),
            tokens=int(body.get('tokens') or 0),
            provider=body.get('provider'),
        )
    except Exception as e:
        return err(str(e), code='record_failed', status=500)
    return ok(result=res)


@router.post('/sync')
async def router_sync(request: Request):
    """Синхронизация матрицы: probe локального сервера по url (или default ollama_url) + кандидаты engine."""
    _bind(request)
    body = await _json(request)
    url = str(body.get('url') or '').strip()
    added = []
    probe = None
    if url:
        probe = _matrix().sync_local_models(url, timeout=float(body.get('timeout') or 2.0))
        added.extend(probe.get('added', []))
    else:
        try:
            from .shared import get_engine, load_cfg
            cfg = load_cfg()
            url = str(cfg.get('ollama_url') or 'http://localhost:11434')
            probe = _matrix().sync_local_models(url, timeout=2.0)
            if probe.get('added'):
                added.extend(probe['added'])
            engine = get_engine()
            if engine is not None:
                added.extend(_matrix().sync_from_engine(engine))
        except Exception as e:
            probe = {'ok': False, 'added': [], 'error': str(e)[:120], 'latency_ms': 0, 'count': 0}
    return ok(added=added, probe=probe, count=len(added), models=len(_matrix().list_models()))


@router.post('/quota/consume')
async def router_quota_consume(request: Request):
    """R-051: consume(provider, tokens, cost_usd) с hard-stop (ok=False + code при исчерпании)."""
    _bind(request)
    body = await _json(request)
    provider = str(body.get('provider') or '')
    if not provider:
        return err('provider required', code='provider_required')
    try:
        res = _quota().consume(provider, int(body.get('tokens') or 0), cost_usd=float(body.get('cost_usd') or 0.0))
    except Exception as e:
        return err(str(e), code='consume_failed', status=500)
    payload = {'consume': {k: v for k, v in res.items() if k != 'remaining'}, 'remaining': res['remaining']}
    return ok(**payload)


@router.post('/quota/headers')
async def router_quota_headers(request: Request):
    """R-051/ADR-16: auto-refresh remaining из rate-limit headers ответа провайдера."""
    _bind(request)
    body = await _json(request)
    provider = str(body.get('provider') or '')
    if not provider:
        return err('provider required', code='provider_required')
    headers = body.get('headers') if isinstance(body.get('headers'), dict) else {}
    res = _quota().apply_headers(provider, headers)
    return ok(applied=res)


@router.post('/quota/reset')
async def router_quota_reset(request: Request):
    _bind(request)
    body = await _json(request)
    provider = body.get('provider')
    res = _quota().reset(str(provider) if provider else None)
    return ok(reset=res)
