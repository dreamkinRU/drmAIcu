# -*- coding: utf-8 -*-
"""api.routes_skills_marketplace — Lane8 MKT (Phase E, R-062/R-063, issue #119): REST маркетплейса пакетов навыков.

Локально v1.0, БЕЗ публикации (ADR-07): импорт только из локальной папки/.zip, никаких remote/publish-
эндпоинтов (guard tests/test_skills_index.py::test_no_publication_surface на api/routes_skills).
- read-only: GET /api/skills/marketplace, /revoked, /audit, /chain/{package_id}.
- mutating: POST /api/skills/marketplace/{sign,verify,install,revoke} — только через origin-guard
  (local_origin_guard require_origin=True, SEC-01/R-014; main.py монтирует все роутеры).

Логика: core/skills/marketplace.py (MKT-01: подпись HMAC-SHA256 + hash в manifest.json пакета, fail closed
без валидной подписи, rev/validate обязателен, sandbox-контракт core.sandbox.verify_package lazy-import),
core/skills/provenance.py (MKT-02: audit + provenance-цепочка + revoked-лист).
Регистрация — одна строка в api/__init__.py (ALL_ROUTERS); main.py не меняется.
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core.skills.manager import get_skill_manager
from core.skills.marketplace import get_marketplace

router = APIRouter(prefix='/api/skills/marketplace')


def ok(**payload):
    return JSONResponse({'success': True, **payload})


def err(message, code='error', status=400, **extra):
    return JSONResponse({'success': False, 'error': message, 'code': code, **extra},
                        status_code=status)


async def _json(request: Request):
    try:
        body = await request.json()
        return body if isinstance(body, dict) else {}
    except Exception:
        return {}


def _path(body):
    path = body.get('path')
    if not isinstance(path, str) or not path.strip():
        return None, err('path required (local package directory or .zip)', 'invalid_path')
    return path.strip(), None


# --- read-only ---

@router.get('')
def marketplace_list():
    return get_marketplace().list()


@router.get('/revoked')
def marketplace_revoked():
    r = get_marketplace().list()
    if not r.get('success'):
        return JSONResponse(r, status_code=422)
    return ok(revoked=r['marketplace']['revoked'])


@router.get('/audit')
def marketplace_audit():
    return ok(audit=get_marketplace().audit_tail(200))


@router.get('/chain/{package_id}')
def marketplace_chain(package_id: str):
    return ok(package_id=package_id, chain=get_marketplace().chain(package_id))


# --- R-181 (lane58, issue #232, волна 10): витрина / verify-installed (read-only) ---

@router.get('/packs')
def marketplace_packs():
    return get_marketplace().packs()


@router.get('/installed/{package_id}')
def marketplace_verify_installed(package_id: str):
    r = get_marketplace().verify_installed(package_id)
    if not r.get('success'):
        return JSONResponse(r, status_code=422)
    return JSONResponse(r, status_code=200 if r.get('ok') else 422)
@router.get('/backups/{package_id}')
def marketplace_backups(package_id: str):
    r = get_marketplace().list_package_backups(package_id)
    if r.get('code') == 'not_found':
        return JSONResponse(r, status_code=404)
    return JSONResponse(r, status_code=200 if r.get('success') else 422)


# --- mutating (origin-guard SEC-01) ---

@router.post('/sign')
async def marketplace_sign(request: Request):
    body = await _json(request)
    path, e = _path(body)
    if e:
        return e
    r = get_marketplace().sign_package(path, body.get('key_id'))
    return JSONResponse(r, status_code=200 if r.get('success') else 422)


@router.post('/verify')
async def marketplace_verify(request: Request):
    body = await _json(request)
    path, e = _path(body)
    if e:
        return e
    r = get_marketplace().verify_package_manifest(path)
    r = {'success': bool(r.get('ok')), **r}
    return JSONResponse(r, status_code=200 if r.get('ok') else 422)


@router.post('/install')
async def marketplace_install(request: Request):
    body = await _json(request)
    path, e = _path(body)
    if e:
        return e
    tok = body.get('review_token')
    r = get_marketplace().install_package(path, mgr=get_skill_manager(),
                                          review_token=tok if isinstance(tok, str) and tok else None)
    return JSONResponse(r, status_code=200 if r.get('success') else 422)


# --- R-181 (b, lane58, issue #232): preview (single-use review_token) + rollback_pack (origin-guard) ---

@router.post('/install/preview')
async def marketplace_install_preview(request: Request):
    body = await _json(request)
    path, e = _path(body)
    if e:
        return e
    r = get_marketplace().preview_install(path, mgr=get_skill_manager())
    return JSONResponse(r, status_code=200 if r.get('success') else 422)


@router.post('/rollback')
async def marketplace_rollback(request: Request):
    body = await _json(request)
    pid = body.get('package_id')
    if not isinstance(pid, str) or not pid.strip():
        return err('package_id required', 'invalid_package_id')
    rev = body.get('rev')
    if isinstance(rev, str) and rev:
        r = get_marketplace().rollback_pack(pid.strip(), rev=rev, mgr=get_skill_manager())
    else:
        r = get_marketplace().rollback_package(pid.strip(), reason=body.get('reason') or '')
    if r.get('code') == 'not_found':
        return JSONResponse(r, status_code=404)
    return JSONResponse(r, status_code=200 if r.get('success') else 422)


@router.post('/revoke')
async def marketplace_revoke(request: Request):
    body = await _json(request)
    r = get_marketplace().revoke(body.get('package_id'), reason=body.get('reason') or '')
    if r.get('code') == 'not_found':
        return JSONResponse(r, status_code=404)
    return JSONResponse(r, status_code=200 if r.get('success') else 422)

