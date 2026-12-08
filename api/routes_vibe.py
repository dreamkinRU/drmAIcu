# -*- coding: utf-8 -*-
"""api.routes_vibe — Lane4 VIBE (Phase C, issue #110): REST для VIBE-01/02/03 (R-054..R-056).

Read-only: GET /api/vibe/status, /api/vibe/runs, /api/vibe/runs/{run_id}, /api/vibe/journal, /api/vibe/metrics.
Mutating (POST, guard: глобальный local_origin_guard в main.py, require_origin=True, SEC-01/R-014):
/api/vibe/run (запуск vibe-цикла), /api/vibe/runs/{id}/resume (checkpoint/resume после kill -9),
Lane7 LOOPS (issue #118, R-058): per-run checkpoints core/vibe/checkpoint.py → data/vibe/checkpoints/
(read-only GET /api/vibe/checkpoints; run detail + checkpoint; resume принимает опциональный confirmation_token для CRITICAL apply).
/api/vibe/runs/{id}/cancel, /api/vibe/runs/{id}/apply (PATCHMASTER; CRITICAL targets — single-use token),
/api/vibe/runs/{id}/confirm (выдать token для CRITICAL apply), /api/vibe/runs/{id}/feedback (thumbs_down → heal).
Lane9 AUTO (issue #124, R-064): автономный долгий цикл core/vibe/auto.py поверх vibe+council+checkpoint —
read-only GET /api/vibe/auto, /api/vibe/auto/cycles, /api/vibe/auto/cycles/{id}, /api/vibe/auto/journal,
/api/vibe/auto/metrics; mutating POST /api/vibe/auto/start, /api/vibe/auto/kill (глобальный kill-switch),
/api/vibe/auto/{cycle_id}/stop (kill-switch цикла), /api/vibe/auto/{cycle_id}/resume (kill -9 → checkpoint;
опц. confirmation_token для CRITICAL-шага). CRITICAL без валидного single-use token не выполняется.
Единый формат ответов {'success': ...}. Регистрация — одна строка в api/__init__.py (ALL_ROUTERS).
"""
import os
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .shared import BASE
from core import obs as _obs
from core.vibe import journal_read
from core.vibe.auto import get_auto_loop
from core.vibe.loop import get_vibe_loop

router = APIRouter(prefix='/api/vibe')

_VIBE_CM = None


def _vibe_cm():
    """Wave 19: single-use confirmation tokens (TTL 15 мин)."""
    global _VIBE_CM
    if _VIBE_CM is None:
        from core.plugins.confirmations import ConfirmationManager
        _VIBE_CM = ConfirmationManager(path=os.path.join(BASE, 'data', 'vibe', 'confirmations.json'))
    return _VIBE_CM


def _require_token(body, operation, params):
    from core.plugins.confirmations import ConfirmationError
    if not isinstance(body, dict):
        body = {}
    token = body.get('confirmation_token')
    cm = _vibe_cm()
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


@router.get('/autonomy/status')
def vibe_autonomy_status(request: Request):
    """lane46 R-126+R-136+R-147 (issue #194): read-only доменный статус автономии — реестр runs, лимиты, kill-switch, сценарии по mode, security-политика READ/WRITE/CRITICAL + deny-by-default, pending confirmations (redacted), метрики auto_loop.*."""
    cid = _cid(request)
    from core.vibe.autonomy import autonomy_status
    return ok(correlation_id=cid, **autonomy_status())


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
    body = await _json(request)
    ok, err = _require_token(body, 'vibe.run.cancel', {'run_id': str(run_id)})
    if err is not None:
        return err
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


# --- Lane9 AUTO (issue #124, R-064): автономный цикл core/vibe/auto.py ---


@router.get('/auto')
def vibe_auto_root(request: Request):
    cid = _cid(request)
    auto = get_auto_loop()
    return ok(status=auto.status(), metrics=auto.metrics(), correlation_id=cid)


@router.get('/auto/cycles')
def vibe_auto_cycles(request: Request, limit: int = 50):
    _cid(request)
    return ok(cycles=get_auto_loop().list_cycles(limit=limit))


@router.get('/auto/cycles/{cycle_id}')
def vibe_auto_cycle_detail(cycle_id: str, request: Request):
    _cid(request)
    auto = get_auto_loop()
    cycle = auto.get_cycle(cycle_id)
    if cycle is None:
        return err('cycle not found: %s' % cycle_id, 'not_found', 404)
    return ok(cycle=cycle, journal=auto.journal(limit=100, cycle_id=cycle_id),
              checkpoint=auto.get_checkpoint(cycle_id))


@router.get('/auto/journal')
def vibe_auto_journal(request: Request, limit: int = 100, cycle_id: str = ''):
    _cid(request)
    return ok(journal=get_auto_loop().journal(limit=limit, cycle_id=cycle_id or None))


@router.get('/auto/metrics')
def vibe_auto_metrics(request: Request):
    _cid(request)
    return ok(metrics=get_auto_loop().metrics())


@router.post('/auto/start')
async def vibe_auto_start(request: Request):
    _cid(request)
    body = await _json(request)
    r = get_auto_loop().start(
        body.get('task', ''),
        mode=str(body.get('mode') or 'single'),
        apply=bool(body.get('apply')),
        max_tasks=body.get('max_tasks'),
        max_hours=body.get('max_hours'),
        max_tasks_per_hour=body.get('max_tasks_per_hour'),
        council=bool(body.get('council')),
        background=bool(body.get('background', True)),
        max_iterations=body.get('max_iterations'),
        confirmation_token=body.get('confirmation_token') or None,
    )
    status = 200 if r.get('success') else 422
    return JSONResponse(r, status_code=status)


@router.post('/auto/kill')
async def vibe_auto_kill_all(request: Request):
    """R-064 kill-switch: глобальная остановка всех running-циклов."""
    _cid(request)
    body = await _json(request)
    ok_t, err = _require_token(body, 'vibe.auto.kill', {})
    if err is not None:
        return err
    return ok(**get_auto_loop().kill_all())


@router.post('/auto/{cycle_id}/stop')
async def vibe_auto_stop(cycle_id: str, request: Request):
    """R-064 kill-switch цикла: остановка между шагами, статус killed, запись в journal."""
    _cid(request)
    await _json(request)
    r = get_auto_loop().stop(cycle_id)
    return JSONResponse(r, status_code=200 if r.get('success') else (404 if r.get('code') == 'not_found' else 422))


@router.post('/auto/{cycle_id}/resume')
async def vibe_auto_resume(cycle_id: str, request: Request):
    """R-064 resume после kill -9: последний checkpoint с диска → продолжение цикла; CRITICAL — с token."""
    _cid(request)
    body = await _json(request)
    r = get_auto_loop().resume(cycle_id, confirmation_token=body.get('confirmation_token') or None)
    code = r.get('code')
    status = 200 if r.get('success') else (404 if code == 'not_found' else 409 if code in ('confirmation_required', 'bad_status') else 403 if code in ('confirmation_invalid', 'checkpoint_unreadable') else 422)
    return JSONResponse(r, status_code=status)


# --- lane36 VIBE-PIPELINE (issue #178, R-111): multi-model pipeline — варианты → self-check → judge ---

@router.post('/pipeline/run')
async def vibe_pipeline_run(request: Request):
    """R-111 mutating: request → N вариантов от разных моделей → self-check каждого (R-092 песочница)
    → judge выбирает лучший → patch в ответе (НЕ применяется автоматически — дальше PATCHMASTER с confirm)."""
    from core.vibe.orchestrator import Orchestrator
    from core.vibe.selfcheck import SelfCheck
    from core.vibe import redact_obj
    _cid(request)
    body = await _json(request)
    req_text = str(body.get('request') or '').strip()
    if not req_text:
        return JSONResponse({'success': False, 'code': 'empty_request', 'error': 'request пустой'}, status_code=422)
    orch = Orchestrator(self_check=SelfCheck().run)
    res = orch.run(req_text)
    out = {'success': bool(res.get('success')), 'subtasks': redact_obj(res.get('subtasks')),
           'patch': redact_obj(res.get('patch'))}
    if not res.get('success'):
        out['code'] = res.get('code') or 'no_winner'
        out['error'] = res.get('error') or ''
    return JSONResponse(out, status_code=200 if res.get('success') else 422)


# --- lane26 SELF-CHECK (issue #156, R-092): self-check патча в изолированной песочнице ---

@router.get('/selfcheck/status')
def vibe_selfcheck_status(request: Request):
    """R-092 read-only: последний verdict self-check + лимиты."""
    from core.vibe.selfcheck import SelfCheck
    _cid(request)
    return ok(selfcheck=SelfCheck().status(),
              limits={'max_duration_sec': 600, 'note': 'fail-closed: упавший self-check = патч не применяется'})


@router.post('/selfcheck/run')
async def vibe_selfcheck_run(request: Request):
    """R-092 mutating: прогнать self-check для патча run'а (или произвольного patch из body)."""
    from core.vibe.selfcheck import SelfCheck
    _cid(request)
    body = await _json(request)
    patch = body.get('patch')
    run_id = str(body.get('run_id') or '')
    if patch is None and run_id:
        run = get_vibe_loop().get_run(run_id)
        if not run:
            return JSONResponse({'success': False, 'code': 'not_found', 'error': 'run not found'}, status_code=404)
        patch = run.get('patch')
    if not isinstance(patch, dict) or not patch.get('operations'):
        return JSONResponse({'success': False, 'code': 'no_patch', 'error': 'нет патча (нужен run_id с patch или patch в body)'}, status_code=422)
    r = SelfCheck().run(patch)
    if run_id:
        try:
            get_vibe_loop().record_selfcheck(run_id, r)
        except Exception:
            pass
    return JSONResponse({'success': True, 'run_id': run_id, 'selfcheck': r}, status_code=200)


# --- lane38 R-122 (VIBE): пресеты цикла (data/vibe/presets.json) ---

@router.get('/presets')
def vibe_presets_list(request: Request):
    """R-122 read-only: пресеты vibe-цикла."""
    from core.vibe.presets import load_presets
    _cid(request)
    return ok(**load_presets())


@router.post('/presets')
async def vibe_presets_save(request: Request):
    """R-122 mutating: сохранить пресет {name, preset{mode, max_iterations, apply, council?}} (origin-guard)."""
    from core.vibe.presets import save_preset
    _cid(request)
    body = await _json(request)
    r = save_preset(body.get('name', ''), body.get('preset'))
    return JSONResponse({'success': bool(r.get('success')), 'name': r.get('name'), 'preset': r.get('preset'), 'error': r.get('error')},
                        status_code=200 if r.get('success') else 400)
