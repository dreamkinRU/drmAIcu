# -*- coding: utf-8 -*-
"""api.routes_skills \u2014 Lane3 SKILL Phase B (R-038..R-041, issue #100): REST навыков (markdown-first).

- R-038/R-039: список навыков и capabilities <skill>.<cap> (формат как у Capability Gateway),
  exec через gateway (core/plugins), метрики skill_execution_latency_p50.
- R-040: редактор .md-навыков \u2014 create/update/validate/preview diff/rollback/delete.
- R-041: локальный индекс пакетов (index.json) и импорт (diff rev/validate + sha256, injection отключен).
- R-076 (lane14 SKILL-IMPORT, issue #134): import-before-trust — `POST /api/skills/import/preview`
  (diff + checks + single-use review_token, без записи), `POST /api/skills/import` с опциональным
  `review_token`, `GET /api/skills/{name}/verify` (rev/validate установленного: sha256 vs index.json).

Регистрация \u2014 одна строка в api/__init__.py (ALL_ROUTERS); main.py монтирует все роутеры сам.
Mutating-запросы защищены глобальным local_origin_guard middleware (require_origin=True, SEC-01/R-014).
"""
import os

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .shared import BASE
from core.skills import contract_v2
from core.skills.manager import SKILL_MD, TOOL_SCHEMA, get_skill_manager
from core.skills.models import SKILL_FORMAT_VERSION

router = APIRouter(prefix='/api/skills')

_SKILLS_CM = None


def _skills_cm():
    """Wave 19: single-use confirmation tokens для деструктивных операций (TTL 15 мин)."""
    global _SKILLS_CM
    if _SKILLS_CM is None:
        from core.plugins.confirmations import ConfirmationManager
        _SKILLS_CM = ConfirmationManager(path=os.path.join(BASE, 'data', 'skills', 'confirmations.json'))
    return _SKILLS_CM


def _require_token(body, operation, params):
    from core.plugins.confirmations import ConfirmationError
    if not isinstance(body, dict):
        body = {}
    token = body.get('confirmation_token')
    cm = _skills_cm()
    if not token:
        item = cm.create('api', operation, params, 'WRITE', 'default')
        return None, JSONResponse({'success': False, 'code': 'confirmation_required', 'operation': operation,
                                    'confirmation_id': item.get('id'), 'ttl_sec': item.get('expires_in'),
                                    'params': params}, status_code=409)
    try:
        cm.consume(token, 'api', operation, 'WRITE', 'default', params)
    except ConfirmationError as e:
        return None, JSONResponse({'success': False, 'code': 'confirmation_invalid', 'error': str(e)}, status_code=403)
    return True, None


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


@router.get('/contract')
def skills_contract():
    """R-074 (lane12 SKILL2): описание контракта скилла v2 (access-классы, files.* capabilities). Read-only."""
    return ok(contract=contract_v2.describe(), format_version=SKILL_FORMAT_VERSION)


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

@router.get('/{name}/verify')
def skill_verify(name: str):
    """R-076 (lane14): rev/validate установленного пакета — sha256 файлов на диске vs index.json (read-only)."""
    r = get_skill_manager().validate_installed(name)
    if r.get('code') == 'not_found':
        return JSONResponse(r, status_code=404)
    return JSONResponse(r, status_code=200 if r.get('success') else 422)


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


# --- импорт пакетов: import-before-trust (R-041 + R-076, lane14, issue #134) ---

@router.post('/import/preview')
async def skills_import_preview(request: Request):
    """R-076: diff-просмотр пакета ДО установки (никаких записей; POST — под origin-guard): scan/injection,
    manifest (подпись + hash проверяются всегда), sandbox-контракт (fail closed если недоступен),
    contract validate, unified diff, single-use review_token для последующего /import."""
    body = await _json(request)
    source = body.get('source')
    if not isinstance(source, str) or not source.strip():
        return err('source required (local package directory or .zip)', 'invalid_source')
    r = get_skill_manager().preview_import(source.strip())
    return JSONResponse(r, status_code=200 if r.get('success') else 422)


@router.post('/import')
async def skills_import(request: Request):
    """R-041/R-076: импорт локального пакета (dir или .zip). Опциональный `review_token` из /import/preview —
    single-use, привязан к source + content hash; rev/validate обязателен, sha256 файлов → index.json."""
    body = await _json(request)
    source = body.get('source')
    if not isinstance(source, str) or not source.strip():
        return err('source required (local package directory or .zip)', 'invalid_source')
    r = get_skill_manager().import_package(source.strip(),
                                           review_token=body.get('review_token') or None)
    return JSONResponse(r, status_code=200 if r.get('success') else 422)


# --- файловые операции в границах FILE-01 (R-075, lane12 SKILL2) ---

def _file_ops():
    mgr = get_skill_manager()
    pm = None
    try:
        from core.plugins import routes as _plugin_routes
        pm = _plugin_routes.get_manager()
    except Exception:
        pm = None
    from core.skills.fileskill import FileSkillOps
    return FileSkillOps(mgr.base, confirmations=getattr(pm, 'confirmations', None) if pm is not None else None)


def _file_result(r):
    return JSONResponse(r, status_code=200 if r.get('success') else 400)


@router.post('/files/read')
async def skills_file_read(request: Request):
    body = await _json(request)
    params = {'path': body.get('path'), 'max_bytes': body.get('max_bytes')}
    return _file_result(_file_ops().exec_capability('files.read', params))


@router.post('/files/list')
async def skills_file_list(request: Request):
    body = await _json(request)
    params = {'path': body.get('path', ''), 'max_entries': body.get('max_entries')}
    return _file_result(_file_ops().exec_capability('files.list', params))


@router.post('/files/search')
async def skills_file_search(request: Request):
    body = await _json(request)
    params = {'pattern': body.get('pattern'), 'path': body.get('path', ''), 'max_results': body.get('max_results')}
    return _file_result(_file_ops().exec_capability('files.search', params))


@router.post('/files/write')
async def skills_file_write(request: Request):
    body = await _json(request)
    params = {'path': body.get('path'), 'content': body.get('content'), 'expected_sha': body.get('expected_sha')}
    r = _file_ops().exec_capability('files.write', params,
                                    confirmation_token=body.get('confirmation_token') or None)
    return _file_result(r)


@router.post('/files/delete')
async def skills_file_delete(request: Request):
    body = await _json(request)
    params = {'path': body.get('path')}
    r = _file_ops().exec_capability('files.delete', params,
                                    confirmation_token=body.get('confirmation_token') or None)
    return _file_result(r)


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
def skills_rollback(name: str, payload: dict = {}):
    # Wave 19 (R-199): откат навыка — single-use confirmation token
    ok, err = _require_token(payload, 'skills.rollback', {'name': str(name)})
    if err is not None:
        return err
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


# --- lane37 R-120 (SKILL): skill-пайплайн run ---

@router.post('/run')
async def skills_run(request: Request):
    """R-120 mutating: run skill по имени {name, params?, confirmation_token?} → результат через Gateway; WRITE — с token."""
    from core.skills.runner import run_skill, SkillRunError
    from core.vibe.loop import get_vibe_loop
    body = await _json(request)
    name = str(body.get('name') or '')
    if not name:
        return err('name обязателен', code='bad_request')
    try:
        gw = get_vibe_loop().exec_action if body.get('use_gateway', True) else None
        r = run_skill(name, params=body.get('params') or {}, confirmation_token=body.get('confirmation_token'),
                      gateway=gw)
        return JSONResponse({'success': True, **r})
    except SkillRunError as e:
        return err(e.message, code=e.code, status=404 if e.code == 'skill_not_found' else 400)
