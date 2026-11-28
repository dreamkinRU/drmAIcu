# -*- coding: utf-8 -*-
"""api.routes_plugins — PLUG-02 (R-017): диагностика плагинов, read-only.

Self-check при старте (core/plugins/routes.startup_plugins → PluginManager.self_check),
health-эндпоинты всех плагинов и версионирование манифестов (registry vs диск vs каталог).

Регистрация — единственный include_router в main.py, и ДО core.plugins.routes.plugin_router,
чтобы /api/plugins/{diagnostics,health,manifests} не перехватывались маршрутом /{pid}.
Все эндпоинты read-only (GET); mutating по-прежнему только через plugin_router + guard."""
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from core.plugins.models import PLUGIN_API_VERSION
from core.plugins.routes import get_last_self_check, get_manager

router = APIRouter(prefix='/api/plugins')


def ok(**payload):
    return JSONResponse({'success': True, **payload})


@router.get('/diagnostics')
def plugins_diagnostics():
    """PLUG-02: полный diagnostics-отчёт — live self-check + startup self-check + health + манифесты."""
    mgr = get_manager()
    try:
        live = mgr.self_check()
    except Exception as e:
        live = {'ok': False, 'error': str(e), 'checks': [], 'manifests': []}
    return ok(
        api_version=PLUGIN_API_VERSION,
        self_check=live,
        startup_self_check=get_last_self_check(),
        health=mgr.health_all(),
        manifests=mgr.manifest_versions(),
        data_warnings=mgr.data_warnings(),
    )


@router.get('/health')
def plugins_health_all():
    """PLUG-02: health всех зарегистрированных плагинов (read-only)."""
    return ok(health=get_manager().health_all(), data_warnings=get_manager().data_warnings())


@router.get('/manifests')
def plugins_manifests():
    """PLUG-02: версионирование манифестов — registry vs манифест на диске vs builtin-каталог (update_available)."""
    return ok(manifests=get_manager().manifest_versions(), core_api_version=PLUGIN_API_VERSION)
