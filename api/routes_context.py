# -*- coding: utf-8 -*-
"""api.routes_context — lane30 CONTEXT (issue #160, R-113 · CTX-01, волна 6): кураторские профили контекста.

Read-only: GET /api/context, /api/context/profiles, /api/context/current,
/api/context/preview?profile=&query=&max_tokens= («что уйдёт в контекст»: список файлов + оценка токенов),
/api/context/build?profile=&query=&max_tokens= (сборка контекстного блока, read-only).
Mutating (POST, guard: глобальный local_origin_guard в main.py, require_origin=True, SEC-01/R-014
+ локальная проверка как в routes_failover): POST /api/context/profile {profile} — выбор профиля для сессии.

Слой над agent_engine не строит контекст в engine — только профили + preview; интеграция с engine —
через публичные read-функции core.context (build_context/preview), если понадобится.
Регистрация — одна строка в api/__init__.py (ALL_ROUTERS, append).
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core import context as _ctx
from core import obs as _obs
from .shared import GuardRejected, check_local_browser_request

router = APIRouter(prefix='/api/context')


def ok(**payload):
    return JSONResponse({'success': True, **payload})


def err(message, code='error', status=400, **extra):
    return JSONResponse({'success': False, 'error': message, 'code': code, **extra}, status_code=status)


def _cid(request: Request):
    cid = _obs.correlation_from_request(request)
    _obs.bind_correlation_id(cid)
    return cid


def _guard(request):
    """Локальная проверка mutating-запроса (как в routes_failover._guard); глобальный middleware — в main.py."""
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


# --- read-only ---

@router.get('')
def context_root(request: Request):
    cid = _cid(request)
    return ok(profiles=_ctx.list_profiles(), current=_ctx.get_profile(), correlation_id=cid)


@router.get('/profiles')
def context_profiles(request: Request):
    cid = _cid(request)
    return ok(profiles=_ctx.list_profiles(), current=_ctx.get_profile(), correlation_id=cid)


@router.get('/current')
def context_current(request: Request):
    cid = _cid(request)
    return ok(profile=_ctx.get_profile(), preview=_ctx.preview(), correlation_id=cid)


@router.get('/preview')
def context_preview(request: Request, profile: str = '', query: str = '', max_tokens: int = 0):
    cid = _cid(request)
    try:
        prev = _ctx.preview(profile=profile or None, query=query or None,
                            max_tokens=max_tokens or None)
    except ValueError as e:
        return err(str(e), 'unknown_profile', 400)
    return ok(preview=prev, correlation_id=cid)


@router.get('/build')
def context_build(request: Request, profile: str = '', query: str = '', max_tokens: int = 0):
    cid = _cid(request)
    try:
        built = _ctx.build_context(profile=profile or None, query=query or None,
                                   max_tokens=max_tokens or None)
    except ValueError as e:
        return err(str(e), 'unknown_profile', 400)
    built['correlation_id'] = cid
    return ok(**built)


# --- mutating (глобальный origin-guard в main.py + локальная проверка) ---

@router.post('/profile')
async def context_set_profile(request: Request):
    cid = _cid(request)
    rejected = _guard(request)
    if rejected is not None:
        return rejected
    body = await _json(request)
    name = str(body.get('profile') or '').strip().lower()
    if not name:
        return err('profile required', 'profile_required', 400, correlation_id=cid)
    try:
        _ctx.set_profile(name)
    except ValueError as e:
        return err(str(e), 'unknown_profile', 400, correlation_id=cid)
    _obs.emit('context.profile_set', 'context profile -> %s' % name, level='info', correlation_id=cid, profile=name)
    return ok(profile=_ctx.get_profile(), preview=_ctx.preview(), correlation_id=cid)
