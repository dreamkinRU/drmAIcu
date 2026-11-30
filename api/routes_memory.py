# -*- coding: utf-8 -*-
"""lane38 R-119 (MEM): REST локальной памяти агента. GET read-only; POST mutating (origin-guard в main.py).

lane57 R-178 (MEMORY-PERSONA, issue #206): профили памяти (persona), export/import, TTL-«забывание».
Read-only: GET /api/memory/profiles (список профилей + привязка к сессии, ?session_id= -> persona),
GET /api/memory/export (JSON, redaction секретов, local-only — без cloud при privacy_mode).
Mutating (POST, origin-guard SEC-01 + класс WRITE через single-use confirmation token TTL 15 мин, R-146):
POST /api/memory/profile (create/update {id?, name, persona?, prefs?, styles?, set_active?}; без token ->
  confirmation_required, с token -> consume + apply),
POST /api/memory/import ({payload} — schema fail-closed на unknown, затем confirmation token),
POST /api/memory/forget ({id} ручное | {expired: true} TTL-sweep — confirmation token).
POST /api/memory/remember — опциональный ttl (сек) per-fact.
"""
import threading

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core import obs as _obs
from .shared import GuardRejected, check_local_browser_request

router = APIRouter(prefix='/api/memory')

_CONFIRMATIONS = None
_CONFIRM_LOCK = threading.Lock()


def _confirmations():
    """In-memory ConfirmationManager (single-use token TTL 15 мин, params-hash) — контракт R-018, как в routes_sandbox."""
    global _CONFIRMATIONS
    with _CONFIRM_LOCK:
        if _CONFIRMATIONS is None:
            from core.plugins.confirmations import ConfirmationManager
            _CONFIRMATIONS = ConfirmationManager(path=None)
        return _CONFIRMATIONS


def _cid(request):
    cid = _obs.correlation_from_request(request)
    _obs.bind_correlation_id(cid)
    return cid


def _guard(request):
    """Локальная проверка mutating-запроса (как в routes_context/routes_sandbox); глобальный middleware — в main.py."""
    if request is not None:
        try:
            check_local_browser_request(request, require_origin=True)
        except GuardRejected as e:
            return JSONResponse({'success': False, 'error': str(e), 'code': e.code}, status_code=e.status)
    return None


async def _json(request: Request):
    try:
        body = await request.json()
        return body if isinstance(body, dict) else {}
    except Exception:
        return {}


def _write_flow(request, cid, capability, params, apply):
    """
    WRITE-flow: без confirmation_token -> pending confirmation (status confirmation_required, 200);
    с token -> consume (single-use, TTL 15 мин, params-hash) -> apply(). 409 на невалидный/повторный token.
    """
    from core.plugins.confirmations import ConfirmationError
    token = str(params.pop('_token', '') or '')
    mgr = _confirmations()
    if not token:
        conf = mgr.create('memory', capability, params, 'write', 'confirm')
        _obs.emit('api.memory.confirmation_required', '%s: confirmation required' % capability,
                  correlation_id=cid, capability=capability, status='confirmation_required')
        return JSONResponse({'success': True, 'status': 'confirmation_required', 'correlation_id': cid,
                             'confirmation': conf})
    try:
        mgr.consume(token, plugin_id='memory', capability=capability, permission='write', policy='confirm', params=params)
    except ConfirmationError as e:
        return JSONResponse({'success': False, 'code': 'confirmation_invalid', 'error': str(e),
                             'correlation_id': cid}, status_code=409)
    return apply()


# --- R-119 read-only ---

@router.get('/list')
def memory_list(request: Request, limit: int = 100):
    from core.memory import list_memory
    try:
        limit = max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        limit = 100
    return JSONResponse({'success': True, 'items': list_memory(limit=limit)})


@router.get('/search')
def memory_search(request: Request, q: str = '', k: int = 5):
    from core.memory import search_memory
    try:
        k = max(1, min(int(k), 50))
    except (TypeError, ValueError):
        k = 5
    return JSONResponse({'success': True, **search_memory(q, k=k)})


# --- R-178 read-only ---

@router.get('/profiles')
def memory_profiles(request: Request, session_id: str = ''):
    """Read-only: профили памяти + активная привязка к сессии; ?session_id= -> persona_for_session."""
    from core.memory import profiles
    cid = _cid(request)
    r = profiles.list_profiles()
    out = {'success': True, 'correlation_id': cid, **r}
    if session_id:
        out['persona'] = profiles.persona_for_session(session_id)
    return JSONResponse(out)


@router.get('/export')
def memory_export(request: Request):
    """Read-only: export памяти+профилей в JSON с redaction секретов; local-only (privacy_mode ON — без cloud)."""
    from core.memory import profiles
    cid = _cid(request)
    r = profiles.export_memory()
    _obs.emit('api.memory.export', 'memory export: %s bytes' % r.get('bytes'),
              correlation_id=cid, bytes=r.get('bytes'), redacted=r.get('redacted'))
    return JSONResponse({'success': bool(r.get('ok')), 'correlation_id': cid, **r})


# --- mutating (origin-guard + WRITE confirmation token) ---

@router.post('/remember')
async def memory_remember(request: Request):
    """R-119 mutating: добавить факт/заметку {text, tags?, ttl?} (origin-guard; ttl — R-178 per-fact TTL, сек)."""
    from core.memory import remember
    body = await _json(request)
    r = remember(body.get('text', ''), tags=body.get('tags') or [], ttl=body.get('ttl'))
    return JSONResponse({'success': bool(r.get('ok')), **r}, status_code=200 if r.get('ok') else 400)


@router.post('/profile')
async def memory_profile(request: Request):
    """R-178 WRITE: create/update профиля {id?, name, persona?, prefs?, styles?, set_active?, confirmation_token?}."""
    from core.memory import profiles
    cid = _cid(request)
    rejected = _guard(request)
    if rejected is not None:
        return rejected
    body = await _json(request)
    token = str(body.get('confirmation_token') or '')
    pid = str(body.get('id') or '').strip()
    name = body.get('name')
    if not pid and not str(name or '').strip():
        return JSONResponse({'success': False, 'code': 'bad_request',
                             'error': 'id (update) или name (create) обязательны', 'correlation_id': cid}, status_code=400)
    params = {'id': pid, 'name': name if name is not None else '', 'persona': body.get('persona'),
              'prefs': body.get('prefs'), 'styles': body.get('styles'),
              'set_active': bool(body.get('set_active')), '_token': token}

    def apply():
        try:
            if params['id']:
                r = profiles.update_profile(params['id'], name=params['name'] or None, persona=params['persona'],
                                            prefs=params['prefs'], styles=params['styles'])
            else:
                r = profiles.create_profile(params['name'], persona=params['persona'] or '',
                                            prefs=params['prefs'], styles=params['styles'])
        except ValueError as e:
            return JSONResponse({'success': False, 'code': 'state_fail_closed', 'error': str(e),
                                 'correlation_id': cid}, status_code=422)
        if not r.get('ok'):
            return JSONResponse({'success': False, 'error': r.get('error', ''), 'correlation_id': cid}, status_code=400)
        if params['set_active']:
            profiles.set_active_profile(r['profile']['id'])
        return JSONResponse({'success': True, 'status': 'applied', 'correlation_id': cid, 'profile': r['profile']})

    return _write_flow(request, cid, 'memory.profile.write', params, apply)


@router.post('/import')
async def memory_import(request: Request):
    """R-178 WRITE: import export-payload {payload, confirmation_token?}. Schema fail-closed на unknown -> 400 без token."""
    from core.memory import profiles
    cid = _cid(request)
    rejected = _guard(request)
    if rejected is not None:
        return rejected
    body = await _json(request)
    payload = body.get('payload')
    ok, errors, norm = profiles.validate_export(payload)
    if not ok:
        return JSONResponse({'success': False, 'code': 'invalid_schema', 'error': '; '.join(errors),
                             'correlation_id': cid}, status_code=400)
    token = str(body.get('confirmation_token') or '')
    params = {'payload': norm, '_token': token}

    def apply():
        try:
            r = profiles.import_memory(norm)
        except ValueError as e:
            return JSONResponse({'success': False, 'code': 'state_fail_closed', 'error': str(e),
                                 'correlation_id': cid}, status_code=422)
        status = 200 if r.get('ok') else 400
        return JSONResponse({'success': bool(r.get('ok')), 'status': 'applied' if r.get('ok') else 'rejected',
                             'correlation_id': cid, **r}, status_code=status)

    return _write_flow(request, cid, 'memory.import', params, apply)


@router.post('/forget')
async def memory_forget(request: Request):
    """R-178 WRITE: забывание — ручное {id} или TTL-sweep {expired: true}; single-use confirmation token (R-146)."""
    from core.memory import profiles
    cid = _cid(request)
    rejected = _guard(request)
    if rejected is not None:
        return rejected
    body = await _json(request)
    mid = str(body.get('id') or '').strip()
    expired = bool(body.get('expired'))
    if not mid and not expired:
        return JSONResponse({'success': False, 'code': 'bad_request',
                             'error': 'id (ручное) или expired=true (TTL-sweep) обязательны', 'correlation_id': cid},
                            status_code=400)
    token = str(body.get('confirmation_token') or '')
    params = {'id': mid, 'expired': expired, '_token': token}

    def apply():
        if expired:
            r = profiles.purge_expired_facts()
            return JSONResponse({'success': True, 'status': 'applied', 'correlation_id': cid, **r})
        r = profiles.forget_fact(mid)
        return JSONResponse({'success': bool(r.get('ok')), 'status': 'applied' if r.get('ok') else 'not_found',
                             'correlation_id': cid, **r}, status_code=200 if r.get('ok') else 404)

    return _write_flow(request, cid, 'memory.forget', params, apply)
