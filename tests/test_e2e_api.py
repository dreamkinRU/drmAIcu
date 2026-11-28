# -*- coding: utf-8 -*-
"""CI-02 (R-028, lane2 CI/OPS, issue #94): интеграционные/e2e-сценарии REST API в CI.

FastAPI-приложение собирается в fixture БЕЗ nicegui-зависимых импортов в самом тесте
(main.py не импортируется): FastAPI() + local_origin_guard middleware + plugin_router +
ALL_ROUTERS — тот же wiring, что в main.py. Клиент — fastapi.testclient.TestClient (httpx).

Сценарии (минимум по issue #94):
- GET /api/updates/overview — read-only read-model (200, success, versions/progress/diagnostics/patches);
- security-guard отклоняет mutating-запрос без Origin (403 origin_required) и пропускает его с валидным loopback-Origin;
- GET /api/agents/capabilities — список capabilities Capability Gateway (AI-01/R-018);
- GET /api/security/audit — карта доверия mutating API (SEC-01/R-014).
"""
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


class _LoopbackClient:
    """ASGI-shim: в проде сервер слушает 127.0.0.1, поэтому клиент loopback.

    TestClient подставляет scope['client'] = ('testclient', ...), а guard в
    api/routes_updates.py (_check_local_browser_request) принимает только loopback —
    поэтому форсируем loopback-клиента, как на реальном запуске."""

    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    """Сборка приложения как в main.py, но без nicegui: guard-middleware + все роутеры."""
    app = FastAPI(title='drmAIcu e2e (CI-02)')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


def test_updates_overview_is_read_only_read_model(client):
    r = client.get('/api/updates/overview')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    overview = data['overview']
    assert {'versions', 'progress', 'diagnostics', 'patches'} <= set(overview)
    versions = overview['versions']
    assert isinstance(versions['running'], str) and versions['running']
    assert r.headers.get('cache-control') == 'no-store'


def test_mutating_api_rejected_without_origin(client):
    r = client.post('/api/project/delete', json={'path': 'definitely-missing-e2e.txt'})
    assert r.status_code == 403
    assert r.json()['code'] == 'origin_required'


def test_mutating_api_rejected_with_foreign_origin(client):
    r = client.post('/api/project/delete', json={'path': 'definitely-missing-e2e.txt'},
                    headers={'Origin': 'https://attacker.example', 'Sec-Fetch-Site': 'cross-site'})
    assert r.status_code == 403
    assert r.json()['code'] in ('origin_rejected', 'cross_site_rejected')


def test_mutating_api_passes_guard_with_local_browser_origin(client):
    r = client.post('/api/project/delete', json={'path': 'definitely-missing-e2e.txt'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    assert r.json()['success'] is False
    assert r.json()['error'] == 'not found'


def test_agents_capabilities_listed(client):
    r = client.get('/api/agents/capabilities')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    caps = data['capabilities']
    assert isinstance(caps, list) and caps
    for c in caps:
        assert isinstance(c['id'], str) and c['id']
        assert isinstance(c['permission'], str) and c['permission']
        assert c['level'] in ('read', 'write', 'critical')


def test_security_audit_lists_mutating_api_with_guards(client):
    r = client.get('/api/security/audit')
    assert r.status_code == 200
    data = r.json()
    assert data['count'] == len(data['mutating_api']) and data['count'] > 5
    assert data['guard']['require_origin'] is True
    assert data['guard']['loopback_only'] is True
    assert all(e['guard'] for e in data['mutating_api'])
    paths = {(e['path'], tuple(e['methods'])) for e in data['mutating_api']}
    assert ('/api/project/delete', ('POST',)) in paths
