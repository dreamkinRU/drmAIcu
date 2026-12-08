# -*- coding: utf-8 -*-
"""REST API для трёхэтапного Update Wizard."""
import asyncio
import ipaddress
import sys
import traceback
from urllib.parse import urlparse

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse

import json

from core.updater.manager import UpdateError, manager, get_updater_settings, set_updater_settings, _etag_matches, ensure_versions_poller

router = APIRouter()

_UPD_CM = None


def _upd_cm():
    """Wave 20 (R-202): single-use confirmation tokens для деструктивных updates-операций (TTL 15 мин)."""
    global _UPD_CM
    if _UPD_CM is None:
        import os
        from core.plugins.confirmations import ConfirmationManager
        from .shared import BASE
        _UPD_CM = ConfirmationManager(path=os.path.join(BASE, 'data', 'updates', 'confirmations.json'))
    return _UPD_CM


async def _body(request):
    try:
        b = await request.json()
        return b if isinstance(b, dict) else {}
    except Exception:
        return {}


def _require_token(body, operation, params):
    from core.plugins.confirmations import ConfirmationError
    if not isinstance(body, dict):
        body = {}
    token = body.get('confirmation_token')
    cm = _upd_cm()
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



def _check_local_browser_request(request: Request, require_origin=True):
    """CSRF/browser-origin барьер для изменяющих состояние endpoint-ов.

    Это защита от cross-site запросов из браузера, не аутентификация против
    другого локального процесса под той же учётной записью ОС.
    """
    origin = request.headers.get("origin")
    if not origin and require_origin:
        raise UpdateError("Для операции обновления требуется заголовок Origin.", "origin_required", 403)
    if origin:
        try:
            parsed = urlparse(origin)
            host = parsed.hostname
        except (ValueError, TypeError):
            raise UpdateError("Некорректный Origin.", "origin_rejected", 403)
        try:
            origin_ip = ipaddress.ip_address(host) if host else None
        except ValueError:
            origin_ip = None
        allowed_name = host in ("localhost", "127.0.0.1", "::1")
        allowed_ip = bool(origin_ip and origin_ip.is_loopback)
        if parsed.scheme != "http" or not (allowed_name or allowed_ip):
            raise UpdateError("Операции обновления доступны только из локального браузера.", "origin_rejected", 403)
    host_header = request.headers.get("host", "")
    try:
        request_host = urlparse("//" + host_header).hostname
        host_ip = ipaddress.ip_address(request_host) if request_host else None
    except ValueError:
        host_ip = None
    if not (request_host in ("localhost", "127.0.0.1", "::1") or (host_ip and host_ip.is_loopback)):
        raise UpdateError("Host header не относится к локальному интерфейсу.", "host_rejected", 403)
    fetch_site = request.headers.get("sec-fetch-site", "").lower()
    if fetch_site == "cross-site":
        raise UpdateError("Cross-site запрос отклонён.", "cross_site_rejected", 403)
    client_host = request.client.host if request.client else ""
    try:
        if not ipaddress.ip_address(client_host).is_loopback:
            raise UpdateError("Запрос должен поступать с локального компьютера.", "client_rejected", 403)
    except ValueError:
        if client_host != "localhost":
            raise UpdateError("Запрос должен поступать с локального компьютера.", "client_rejected", 403)


def _error(exc):
    if isinstance(exc, UpdateError):
        return JSONResponse(
            {"success": False, "error": str(exc), "code": exc.code, "details": getattr(exc, "details", {})},
            status_code=exc.status,
        )
    traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
    return JSONResponse(
        {"success": False, "error": "Внутренняя ошибка Update Manager.", "code": "internal_error", "details": {"exception": type(exc).__name__}},
        status_code=500,
    )


@router.get("/api/updates/versions")
def update_versions(request: Request):
    try:
        _check_local_browser_request(request, require_origin=False)
        force_prs = request.query_params.get("force_prs") in ("1", "true", "yes")
        ensure_versions_poller()
        if not force_prs:
            rev, payload = manager.versions_snapshot()
            etag = '"v%d"' % rev
            if _etag_matches(request.headers.get("if-none-match", ""), etag):
                return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "no-store"})
            return JSONResponse(payload, headers={"ETag": etag, "Cache-Control": "no-store"})
        return JSONResponse(manager.versions(refresh_remote=True, force_prs=True), headers={"Cache-Control": "no-store"})
    except Exception as exc:
        return _error(exc)


@router.get("/api/updates/events")
async def update_events(request: Request):
    """SSE-лента изменений версий: пуши только {rev} при фактическом изменении снапшота;
    клиент дергает /versions условным GET (ETag) — 304 бесплатен. Keepalive против прокси-таймаутов."""
    _check_local_browser_request(request, require_origin=False)
    ensure_versions_poller()

    async def stream():
        last_rev = -1
        idle_ticks = 0
        while True:
            rev = manager.versions_snapshot_rev()
            if rev != last_rev:
                last_rev = rev
                idle_ticks = 0
                yield "data: %s\n\n" % json.dumps({"rev": rev})
            else:
                idle_ticks += 1
                if idle_ticks % 15 == 0:
                    yield ": keepalive\n\n"
            await asyncio.sleep(1.0)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/api/updates/state")
def update_state(request: Request):
    try:
        _check_local_browser_request(request, require_origin=False)
        return JSONResponse(manager.state())
    except Exception as exc:
        return _error(exc)


@router.get("/api/updates/settings")
def update_settings_get(request: Request):
    try:
        _check_local_browser_request(request, require_origin=False)
        return JSONResponse({"success": True, "settings": get_updater_settings()}, headers={"Cache-Control": "no-store"})
    except Exception as exc:
        return _error(exc)


@router.post("/api/updates/settings")
async def update_settings_post(request: Request):
    try:
        _check_local_browser_request(request)
        body = await _body(request)
        body = await _body(request)
        _ok, _err = _require_token(body, 'updates.settings', {'settings': body.get('settings')})
        if _err is not None:
            return _err
        updates = body.get("settings") if isinstance(body, dict) else None
        if not isinstance(updates, dict):
            raise UpdateError("Некорректное тело запроса: ожидается {settings: {...}}.", "invalid_settings", 422)
        saved = set_updater_settings(updates)
        return JSONResponse({"success": True, "settings": saved})
    except Exception as exc:
        return _error(exc)


@router.post("/api/updates/check")
def update_check(request: Request):
    try:
        _check_local_browser_request(request)
        return JSONResponse(manager.check())
    except Exception as exc:
        return _error(exc)


@router.post("/api/updates/push-main")
async def update_push_main(request: Request):
    try:
        _check_local_browser_request(request)
        body = await _body(request)
        _ok, _err = _require_token(body, 'updates.push-main', {})
        if _err is not None:
            return _err
        return JSONResponse(await run_in_threadpool(manager.push_main))
    except Exception as exc:
        return _error(exc)


@router.post("/api/updates/merge-pr")
async def update_merge_pr(request: Request):
    try:
        _check_local_browser_request(request)
        body = await _body(request)
        body = await _body(request)
        _ok, _err = _require_token(body, 'updates.merge-pr', {'number': body.get('number')})
        if _err is not None:
            return _err
        number = body.get("number") if isinstance(body, dict) else None
        if not isinstance(number, int) or isinstance(number, bool) or not (1 <= number <= 1000000):
            raise UpdateError("Некорректный номер PR.", "invalid_pr_number", 422)
        force = body.get("force", False) if isinstance(body, dict) else False
        if force:
            raise UpdateError("Слияние без проверок (force) удалено: merge только при green CI. Обновите ветку PR (pr-update-branch) и дождитесь green.", "force_removed", 422)
        return JSONResponse(await run_in_threadpool(manager.merge_pr, number))
    except Exception as exc:
        return _error(exc)


@router.post("/api/updates/pr-conflicts")
async def update_pr_conflicts(request: Request):
    try:
        _check_local_browser_request(request)
        body = await request.json()
        number = body.get("number") if isinstance(body, dict) else None
        if not isinstance(number, int) or isinstance(number, bool) or not (1 <= number <= 1000000):
            raise UpdateError("Некорректный номер PR.", "invalid_pr_number", 422)
        return JSONResponse(await run_in_threadpool(manager.pr_conflicts, number))
    except Exception as exc:
        return _error(exc)


@router.post("/api/updates/resolve-pr")
async def update_resolve_pr(request: Request):
    try:
        _check_local_browser_request(request)
        body = await _body(request)
        body = await _body(request)
        _ok, _err = _require_token(body, 'updates.resolve-pr', {'number': body.get('number')})
        if _err is not None:
            return _err
        if not isinstance(body, dict):
            raise UpdateError("Некорректное тело запроса.", "invalid_body", 422)
        number = body.get("number")
        if not isinstance(number, int) or isinstance(number, bool) or not (1 <= number <= 1000000):
            raise UpdateError("Некорректный номер PR.", "invalid_pr_number", 422)
        return JSONResponse(await run_in_threadpool(manager.resolve_pr, number, body.get("resolutions"), body.get("message")))
    except Exception as exc:
        return _error(exc)


@router.post("/api/updates/retest-pr")
async def update_retest_pr(request: Request):
    try:
        _check_local_browser_request(request)
        body = await _body(request)
        body = await _body(request)
        _ok, _err = _require_token(body, 'updates.retest-pr', {'number': body.get('number')})
        if _err is not None:
            return _err
        number = body.get("number") if isinstance(body, dict) else None
        if not isinstance(number, int) or isinstance(number, bool) or not (1 <= number <= 1000000):
            raise UpdateError("Некорректный номер PR.", "invalid_pr_number", 422)
        return JSONResponse(await run_in_threadpool(manager.retest_pr, number))
    except Exception as exc:
        return _error(exc)


@router.post("/api/updates/pr-update-branch")
async def update_pr_update_branch(request: Request):
    try:
        _check_local_browser_request(request)
        body = await _body(request)
        body = await _body(request)
        _ok, _err = _require_token(body, 'updates.pr-update-branch', {'number': body.get('number')})
        if _err is not None:
            return _err
        number = body.get("number") if isinstance(body, dict) else None
        if not isinstance(number, int) or isinstance(number, bool) or not (1 <= number <= 1000000):
            raise UpdateError("Некорректный номер PR.", "invalid_pr_number", 422)
        return JSONResponse(await run_in_threadpool(manager.update_pr_branch, number))
    except Exception as exc:
        return _error(exc)


@router.post("/api/updates/branch-delete")
async def update_branch_delete(request: Request):
    try:
        _check_local_browser_request(request)
        body = await _body(request)
        body = await _body(request)
        _ok, _err = _require_token(body, 'updates.branch-delete', {'branch': body.get('branch')})
        if _err is not None:
            return _err
        branch = body.get("branch") if isinstance(body, dict) else None
        if not isinstance(branch, str) or not branch.strip():
            raise UpdateError("Некорректное имя ветки.", "invalid_branch", 422)
        return JSONResponse(await run_in_threadpool(manager.delete_branch, branch.strip()))
    except Exception as exc:
        return _error(exc)


@router.post("/api/updates/incoming")
async def update_incoming(request: Request):
    try:
        _check_local_browser_request(request)
        return JSONResponse(await run_in_threadpool(manager.incoming))
    except Exception as exc:
        return _error(exc)


@router.post("/api/updates/apply")
async def update_apply(request: Request):
    try:
        _check_local_browser_request(request)
        body = await _body(request)
        body = await _body(request)
        _ok, _err = _require_token(body, 'updates.apply', {})
        if _err is not None:
            return _err
        operation_id = body.get("operation_id") if isinstance(body, dict) else None
        if not isinstance(operation_id, str) or len(operation_id) != 32:
            raise UpdateError("Некорректный идентификатор плана.", "invalid_operation_id", 422)
        return JSONResponse(await run_in_threadpool(manager.apply, operation_id))
    except Exception as exc:
        return _error(exc)


@router.post("/api/updates/prepare")
async def update_prepare(request: Request):
    try:
        _check_local_browser_request(request)
        body = await _body(request)
        body = await _body(request)
        _ok, _err = _require_token(body, 'updates.prepare', {})
        if _err is not None:
            return _err
        operation_id = body.get("operation_id") if isinstance(body, dict) else None
        if not isinstance(operation_id, str) or len(operation_id) != 32:
            raise UpdateError("Некорректный идентификатор плана.", "invalid_operation_id", 422)
        return JSONResponse(await run_in_threadpool(manager.prepare, operation_id))
    except Exception as exc:
        return _error(exc)


@router.post("/api/updates/recover")
async def update_recover(request: Request):
    try:
        _check_local_browser_request(request)
        body = await _body(request)
        body = await _body(request)
        _ok, _err = _require_token(body, 'updates.recover', {'operation_id': body.get('operation_id')})
        if _err is not None:
            return _err
        operation_id = body.get("operation_id") if isinstance(body, dict) else None
        manual_confirmation = body.get("manual_confirmation", False) if isinstance(body, dict) else False
        discard_backup = body.get("discard_backup", False) if isinstance(body, dict) else False
        if not isinstance(operation_id, str) or len(operation_id) != 32:
            raise UpdateError("Некорректный идентификатор операции.", "invalid_operation_id", 422)
        if not isinstance(manual_confirmation, bool):
            raise UpdateError("manual_confirmation должен быть логическим значением.", "invalid_manual_confirmation", 422)
        if not isinstance(discard_backup, bool):
            raise UpdateError("discard_backup должен быть логическим значением.", "invalid_discard_backup", 422)
        return JSONResponse(await run_in_threadpool(
            manager.recover, operation_id, manual_confirmation=manual_confirmation, discard_backup=discard_backup
        ))
    except Exception as exc:
        return _error(exc)


@router.get("/api/updates/history")
def update_history(request: Request):
    try:
        _check_local_browser_request(request, require_origin=False)
        return JSONResponse(manager.history())
    except Exception as exc:
        return _error(exc)


@router.get("/api/updates/progress")
def update_progress(request: Request):
    try:
        _check_local_browser_request(request, require_origin=False)
        return JSONResponse(manager.progress())
    except Exception as exc:
        return _error(exc)


@router.get("/api/updates/diagnostics")
def update_diagnostics(request: Request):
    """Read-only структурированная диагностика: безопасные поля, без сырого вывода команд."""
    try:
        _check_local_browser_request(request, require_origin=False)
        return JSONResponse(manager.diagnostics(), headers={"Cache-Control": "no-store"})
    except Exception as exc:
        return _error(exc)


@router.get("/api/updates/overview")
def update_overview(request: Request):
    """Единый read-model обновлений и патчей (UPD-03): версии + прогресс + диагностика + PATCHMASTER."""
    try:
        _check_local_browser_request(request, require_origin=False)
        return JSONResponse(manager.overview(), headers={"Cache-Control": "no-store"})
    except Exception as exc:
        return _error(exc)


@router.post("/api/updates/rebuild-frontend")
async def update_rebuild_frontend(request: Request):
    """Принудительная пересборка dist/ (npm run build) — убирает stale-уведомление 'фронт старше кода'."""
    try:
        _check_local_browser_request(request)
        body = await _body(request)
        _ok, _err = _require_token(body, 'updates.rebuild-frontend', {})
        if _err is not None:
            return _err
        return JSONResponse(await run_in_threadpool(manager.rebuild_frontend))
    except Exception as exc:
        return _error(exc)


@router.post("/api/updates/restart")
async def update_restart(request: Request):
    try:
        _check_local_browser_request(request)
        body = await _body(request)
        body = await _body(request)
        _ok, _err = _require_token(body, 'updates.restart', {})
        if _err is not None:
            return _err
        operation_id = body.get("operation_id") if isinstance(body, dict) else None
        if not isinstance(operation_id, str) or len(operation_id) != 32:
            raise UpdateError("Некорректный идентификатор операции.", "invalid_operation_id", 422)
        return JSONResponse(await run_in_threadpool(manager.request_restart, operation_id))
    except Exception as exc:
        return _error(exc)
