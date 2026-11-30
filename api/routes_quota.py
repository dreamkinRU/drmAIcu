# -*- coding: utf-8 -*-
"""api.routes_quota — lane48 R-171 QUOTA-LEDGER (issue #197, Wave 9 §9.4): REST /api/quota/* поверх core/quota (SQLite data/quota/ledger.db).

- GET  /api/quota/summary — read-only (без guard): entries per provider/model по окнам minute/day/week + cooldowns
  + per-provider day-limit/hard-stop из settings.json; при corrupt БД — status UNAVAILABLE (fail-closed, R-144).
- GET  /api/quota/ledger  — read-only: сырые строки usage (+ cooldowns), limit/provider/window/current_only.
- POST /api/quota/reset   — mutating (WRITE): origin-guard (SEC-01, глобальный local_origin_guard в main.py + локальная
  проверка как в routes_failover) + single-use confirmation token (TTL 15 мин, params-hash; core.plugins.confirmations).
  Без token → 409 confirmation_required + confirmation_id; невалидный/повторный token → 403 confirmation_invalid;
  corrupt БД → 503 unavailable (mutating блокируется, fail-closed).

В ledger только счётчики (provider/model/окно/числа) — без ключей (SEC-02); SSRF не применим (локальная БД).
Метрики quota.* + correlation ID — в core/obs (OBS-01).
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core import obs
from core.plugins.confirmations import ConfirmationError
from core.quota import get_ledger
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
    cid = obs.correlation_from_request(request)
    obs.bind_correlation_id(cid)
    return cid


@router.get('/api/quota/summary')
def s_quota_summary(request: Request, provider: str = ''):
    """Read-only: summary леджера (окна minute/day/week, cooldowns, day-limit hard-stop из settings)."""
    cid = _cid(request)
    s = get_ledger().summary(provider=provider or None)
    obs.emit('api.quota.summary', 'read quota summary (status=%s, providers=%d)' % (s.get('status'), len(s.get('providers', []))),
             correlation_id=cid, path='/api/quota/summary', status=s.get('status'))
    return JSONResponse({'success': True, 'correlation_id': cid, **s})


@router.get('/api/quota/ledger')
def s_quota_ledger(request: Request, limit: int = 200, provider: str = '', window: str = '', current_only: bool = False):
    """Read-only: сырые строки usage + cooldowns (limit до 5000)."""
    cid = _cid(request)
    r = get_ledger().ledger_rows(limit=limit, provider=provider or None, window=window or None, current_only=current_only)
    obs.emit('api.quota.ledger', 'read quota ledger rows=%d (status=%s)' % (r.get('count', 0), r.get('status')),
             correlation_id=cid, path='/api/quota/ledger', status=r.get('status'))
    return JSONResponse({'success': True, 'correlation_id': cid, **r})


@router.post('/api/quota/reset')
async def s_quota_reset(payload: dict, request: Request = None):
    """Mutating (WRITE, origin-guard + single-use confirmation token TTL 15 мин, params-hash).

    Body: {provider?, model?, confirmation_token?}. Без token → 409 confirmation_required (+confirmation_id);
    с валидным token → сброс usage/cooldowns → 200. Повтор/невалидный → 403 confirmation_invalid."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    body = payload if isinstance(payload, dict) else {}
    provider = str(body.get('provider') or '') or None
    model = str(body.get('model') or '') or None
    token = body.get('confirmation_token')
    led = get_ledger()
    if not token:
        item = led.create_reset_confirmation(provider=provider, model=model)
        return JSONResponse({'success': False, 'code': 'confirmation_required', 'operation': 'quota.reset',
                             'confirmation_id': item.get('id'), 'ttl_sec': item.get('expires_in'),
                             'params': {'provider': provider or '', 'model': model or ''},
                             'correlation_id': cid}, status_code=409)
    try:
        led.consume_reset_confirmation(token, provider=provider, model=model)
    except ConfirmationError as e:
        obs.inc('quota.ledger.confirmation_invalid')
        return JSONResponse({'success': False, 'code': 'confirmation_invalid', 'error': str(e),
                             'correlation_id': cid}, status_code=403)
    r = led.reset(provider=provider, model=model)
    if not r.get('ok'):
        return JSONResponse({'success': False, 'code': 'unavailable', 'status': r.get('status'),
                             'error': r.get('error', ''), 'correlation_id': cid}, status_code=503)
    obs.emit('api.quota.reset', 'quota ledger reset provider=%s model=%s' % (provider or 'all', model or 'all'),
             level='warning', correlation_id=cid, path='/api/quota/reset')
    return JSONResponse({'success': True, 'correlation_id': cid, 'reset': r})
