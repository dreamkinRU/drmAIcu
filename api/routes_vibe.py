# -*- coding: utf-8 -*-
"""api.routes_vibe — Lane4 VIBE (Phase C, issue #110): REST для VIBE-01/02/03 (R-054..R-056).

Read-only: GET /api/vibe/status, /api/vibe/runs, /api/vibe/runs/{run_id}, /api/vibe/journal, /api/vibe/metrics.
Mutating (POST, guard: глобальный local_origin_guard в main.py, require_origin=True, SEC-01/R-014):
/api/vibe/run (запуск vibe-цикла), /api/vibe/runs/{id}/resume (checkpoint/resume после kill -9),
Lane7 LOOPS (issue #118, R-058): per-run checkpoints core/vibe/checkpoint.py → data/vibe/checkpoints/
(read-only GET /api/vibe/checkpoints; run detail + checkpoint; resume принимает опциональный confirmation_token для CRITICAL apply).
/api/vibe/runs/{id}/cancel, /api/vibe/runs/{id}/apply (PATCHMASTER; CRITICAL targets — single-use token),
/api/vibe/runs/{id}/confirm (выдать token для CRITICAL apply), /api/vibe/runs/{id}/feedback (thumbs_down → heal).
Единый формат ответов {'success': ...}. Регистрация — одна строка в api/__init__.py (ALL_ROUTERS).
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core import obs as _obs
from core.vibe import journal_read
from core.vibe.loop import get_vibe_loop

router = APIRouter(prefix='/api/vibe')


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


def _cid(request: Request):
    cid = _obs.correlation_from_request(request)
    _obs.bind_correlation_id(cid)
    return cid


# --- read-only ---

@router.get('')
def vibe_root(request: Request):
    cid = _cid(request)
    loop = get_vibe_loop()
    return ok(status=loop.status(), metrics=loop.metrics(), correlation_id=cid)


@router.get('/status')
def vibe_status(request: Request):
    cid = _cid(request)
    loop = get_vibe_loop()
    return ok(status=loop.status(), correlation_id=cid)


@router.get('/runs')
def vibe_runs(request: Request, limit: int = 50):
    _cid(request)
    return ok(runs=get_vibe_loop().list_runs(limit=limit))


@router.get('/runs/{run_id}')
def vibe_run_detail(run_id: str, request: Request):
    _cid(request)
    run = get_vibe_loop().get_run(run_id)
    if run is None:
        return err('run not found: %s' % run_id, 'not_found', 404)
    return ok(run=run, journal=journal_read(limit=100, run_id=run_id), checkpoint=get_vibe_loop().get_checkpoint(run_id))


@router.get('/journal')
def vibe_journal(request: Request, limit: int = 100, run_id: str = ''):
    _cid(request)
    return ok(journal=journal_read(limit=limit, run_id=run_id or None))


@router.get('/metrics')
def vibe_metrics(request: Request):
    _cid(request)
    return ok(metrics=get_vibe_loop().metrics())


@router.get('/checkpoints')
def vibe_checkpoints(request: Request, limit: int = 200):
    """R-058 (lane7 issue #118): per-run checkpoint-файлы (read-only)."""
    _cid(request)
    return ok(checkpoints=get_vibe_loop().list_checkpoints(limit=limit))


# --- mutating (глобальный origin-guard в main.py) ---

@router.post('/run')
async def vibe_run(request: Request):
    _cid(request)
    body = await _json(request)
    r = get_vibe_loop().run(
        body.get('request', ''),
        mode=str(body.get('mode') or 'single'),
        apply=bool(body.get('apply')),
        max_iterations=body.get('max_iterations'),
        confirmation_token=body.get('confirmation_token') or None,
    )
    status = 200 if r.get('success') else 422
    return JSONResponse(r, status_code=status)


@router.post('/runs/{run_id}/resume')
async def vibe_resume(run_id: str, request: Request):
    _cid(request)
    body = await _json(request)
    r = get_vibe_loop().resume(run_id, confirmation_token=body.get('confirmation_token') or None)
    return JSONResponse(r, status_code=200 if r.get('success') else (404 if r.get('code') == 'not_found' else 422))


@router.post('/runs/{run_id}/cancel')
async def vibe_cancel(run_id: str, request: Request):
    _cid(request)
    await _json(request)
    r = get_vibe_loop().cancel(run_id)
    return JSONResponse(r, status_code=200 if r.get('success') else (404 if r.get('code') == 'not_found' else 422))


@router.post('/runs/{run_id}/apply')
async def vibe_apply(run_id: str, request: Request):
    _cid(request)
    body = await _json(request)
    r = get_vibe_loop().apply_run(run_id, confirmation_token=body.get('confirmation_token') or None)
    code = r.get('code')
    status = 200 if r.get('success') else (404 if code == 'not_found' else 409 if code in ('confirmation_required', 'bad_status') else 422)
    if code == 'confirmation_invalid':
        status = 403
    return JSONResponse(r, status_code=status)


@router.post('/runs/{run_id}/confirm')
async def vibe_confirm(run_id: str, request: Request):
    _cid(request)
    await _json(request)
    r = get_vibe_loop().request_confirmation(run_id)
    return JSONResponse(r, status_code=200 if r.get('success') else (404 if r.get('code') == 'not_found' else 422))


@router.post('/runs/{run_id}/feedback')
async def vibe_feedback(run_id: str, request: Request):
    _cid(request)
    body = await _json(request)
    r = get_vibe_loop().feedback(run_id, str(body.get('verdict') or ''), note=str(body.get('note') or ''))
    return JSONResponse(r, status_code=200 if r.get('success') else (404 if r.get('code') == 'not_found' else 422))
