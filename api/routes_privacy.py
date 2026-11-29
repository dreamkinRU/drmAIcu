# -*- coding: utf-8 -*-
"""api.routes_privacy — lane29 PRIVACY (issue #159, R-099): глобальный privacy_mode.

Read-only: GET /api/privacy/status (статус: privacy_mode, storage_state, external_calls blocked/allowed, redaction),
GET /api/privacy/journal (data/privacy/journal.jsonl, уже redacted).
Mutating (POST, origin-guard SEC-01 — глобальный middleware в main.py + локальная проверка как в routes_failover):
POST /api/privacy/mode {'enabled': bool, 'note': str} — toggle privacy_mode (envelope state.json, fail-closed write-guard).
Все ответы — JSONResponse({'success': ...}); correlation ID — из X-Correlation-ID (core/obs, OBS-01).
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core import obs as _obs
from core import privacy as _priv
from .shared import GuardRejected, check_local_browser_request

router = APIRouter()


def _guard(request):
    """Локальная проверка mutating-запроса (как routes_failover._guard); глобальный middleware — в main.py."""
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


@router.get('/api/privacy/status')
def s_privacy_status(request: Request):
    """Read-only: privacy_mode + storage_state + external_calls (blocked/allowed) + redaction + scope."""
    cid = _cid(request)
    st = _priv.status()
    st['success'] = True
    st['correlation_id'] = cid
    _obs.emit('api.privacy.status', 'read privacy status', correlation_id=cid, privacy_mode=st['privacy_mode'])
    return JSONResponse(st)


@router.get('/api/privacy/journal')
def s_privacy_journal(request: Request, limit: int = 50):
    """Read-only: журнал переключений режима (уже redacted, SEC-02)."""
    cid = _cid(request)
    _obs.emit('api.privacy.journal', 'read privacy journal', correlation_id=cid, path='/api/privacy/journal')
    return JSONResponse({'success': True, 'correlation_id': cid, 'journal': _priv.journal_read(limit=limit)})


@router.post('/api/privacy/mode')
def s_privacy_mode(payload: dict, request: Request = None):
    """Mutating toggle: {'enabled': bool, 'note': str}. Fail-closed запись envelope (unknown schema -> 409, no downgrade)."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    enabled = payload.get('enabled') if isinstance(payload, dict) else None
    if not isinstance(enabled, bool):
        return JSONResponse({'success': False, 'code': 'bad_enabled', 'error': 'enabled должен быть boolean'}, status_code=400)
    note = str(payload.get('note') or '')[:500]
    try:
        st = _priv.set_mode(enabled, note)
    except ValueError as e:
        return JSONResponse({'success': False, 'code': 'write_guard', 'error': str(e)[:200]}, status_code=409)
    st['success'] = True
    st['correlation_id'] = cid
    _obs.emit('api.privacy.mode', 'privacy_mode -> %s' % ('ON' if enabled else 'OFF'),
              level='warning' if enabled else 'info', correlation_id=cid, privacy_mode=enabled)
    return JSONResponse(st)
