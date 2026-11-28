# -*- coding: utf-8 -*-
"""api.routes_skills \u2014 Lane3 SKILL Phase B (R-038..R-041, issue #100): REST навыков (markdown-first).

- R-038/R-039: список навыков и capabilities <skill>.<cap> (формат как у Capability Gateway),
  exec через gateway (core/plugins), метрики skill_execution_latency_p50.
- R-040: редактор .md-навыков \u2014 create/update/validate/preview diff/rollback/delete.
- R-041: локальный индекс пакетов (index.json) и импорт (diff rev/validate + sha256, injection отключен).

Регистрация \u2014 одна строка в api/__init__.py (ALL_ROUTERS); main.py монтирует все роутеры сам.
Mutating-запросы защищены глобальным local_origin_guard middleware (require_origin=True, SEC-01/R-014).
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core.skills.manager import SKILL_MD, TOOL_SCHEMA, get_skill_manager
from core.skills.models import SKILL_FORMAT_VERSION

router = APIRouter(prefix='/api/skills')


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


# --- read-only ---

@router.get('')
def skills_list():
    mgr = get_skill_manager()
    return ok(format_version=SKILL_FORMAT_VERSION, skills=mgr.list_skills(), metrics=mgr.metrics())


@router.get('/capabilities')
def skills_capabilities():
    return ok(capabilities=get_skill_manager().capabilities(), format_version=SKILL_FORMAT_VERSION)


@router.get('/metrics')
def skills_metrics():
    return ok(metrics=get_skill_manager().metrics())


@router.get('/index')
def skills_index():
    return get_skill_manager().index()


@router.get('/{name}')
def skill_detail(name: str):
    rec = get_skill_manager().get(name)
    if rec is None:
        return err('skill not found: %s' % name, 'not_found', 404)
    return ok(skill=rec.public(details=True))


@router.get('/{name}/source')
def skill_source(name: str):
    src = get_skill_manager().source(name)
    if src is None:
        return err('skill not found: %s' % name, 'not_found', 404)
    return ok(name=name, files={SKILL_MD: src[0], TOOL_SCHEMA: src[1]})


# --- exec через Capability Gateway (R-039) ---

@router.post('/exec')
async def skills_exec(request: Request):
    body = await _json(request)
    r = get_skill_manager().exec_capability(
        body.get('capability', ''),
        params=body.get('params'),
        confirmation_token=body.get('confirmation_token') or None,
    )
    return JSONResponse(r, status_code=200 if r.get('success') else 400)


# --- импорт пакетов (R-041) ---

@router.post('/import')
async def skills_import(request: Request):
    body = await _json(request)
    source = body.get('source')
    if not isinstance(source, str) or not source.strip():
        return err('source required (local package directory)', 'invalid_source')
    r = get_skill_manager().import_package(source.strip())
    return JSONResponse(r, status_code=200 if r.get('success') else 422)


# --- CRUD редактора (R-040) ---

@router.post('')
async def skills_create(request: Request):
    body = await _json(request)
    r = get_skill_manager().create_skill(body.get('name'), body.get('content'), body.get('schema'))
    return JSONResponse(r, status_code=200 if r.get('success') else 422)


@router.put('/{name}')
async def skills_update(name: str, request: Request):
    body = await _json(request)
    r = get_skill_manager().update_skill(name, content=body.get('content'), schema_text=body.get('schema'))
    if r.get('code') == 'not_found':
        return JSONResponse(r, status_code=404)
    return JSONResponse(r, status_code=200 if r.get('success') else 422)


@router.post('/{name}/validate')
async def skills_validate(name: str, request: Request):
    body = await _json(request)
    r = get_skill_manager().validate_draft(name, content=body.get('content'), schema_text=body.get('schema'))
    return JSONResponse(r)


@router.post('/{name}/preview')
async def skills_preview(name: str, request: Request):
    body = await _json(request)
    r = get_skill_manager().preview_diff(name, content=body.get('content'), schema_text=body.get('schema'))
    if r.get('code') == 'invalid_name':
        return JSONResponse(r, status_code=400)
    return JSONResponse(r)


@router.post('/{name}/rollback')
def skills_rollback(name: str):
    r = get_skill_manager().rollback_skill(name)
    if r.get('code') in ('invalid_name', 'not_found'):
        return JSONResponse(r, status_code=404 if r.get('code') == 'not_found' else 400)
    return JSONResponse(r, status_code=200 if r.get('success') else 422)


@router.delete('/{name}')
def skills_delete(name: str):
    r = get_skill_manager().delete_skill(name)
    if r.get('code') in ('invalid_name', 'not_found'):
        return JSONResponse(r, status_code=404 if r.get('code') == 'not_found' else 400)
    return JSONResponse(r)
