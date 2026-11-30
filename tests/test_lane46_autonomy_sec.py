# -*- coding: utf-8 -*-
"""lane46 R-126+R-136+R-147 (issue #194): доменный статус автономии + deny-by-default security.

core/vibe/autonomy.py + GET /api/vibe/autonomy/status; R-147: classify_permission/unknown_permission_guard
+ GET /api/security/permissions. Read-only.
"""
import os
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
from core.vibe import auto as auto_mod  # noqa: E402
from core.vibe.autonomy import TARGETS, autonomy_status  # noqa: E402
from core.plugins.permissions import (  # noqa: E402
    UNKNOWN_PERMISSION_DEFAULT_LEVEL,
    classify_permission,
    is_known_permission,
)
import guards  # noqa: E402


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu lane46 e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return TestClient(_LoopbackClient(app))


def test_r147_deny_by_default_unknown():
    assert UNKNOWN_PERMISSION_DEFAULT_LEVEL == 'critical'
    assert classify_permission('repos.read') == 'read'
    assert classify_permission('repos.sync') == 'write'
    assert classify_permission('repos.remote.delete') == 'critical'
    assert classify_permission('brand.new.action') == 'critical'  # unknown -> CRITICAL
    assert is_known_permission('repos.read') is True
    assert is_known_permission('brand.new.action') is False
    assert guards.unknown_permission_guard('brand.new.action') is not None
    assert guards.unknown_permission_guard('repos.read') is None


def test_autonomy_status_shape(tmp_path, monkeypatch):
    monkeypatch.setattr(auto_mod, 'AUTO_DIR', str(tmp_path / 'auto'))
    auto_mod.set_auto_loop(None)
    st = autonomy_status()
    assert st['domain'] == 'autonomy'
    assert st['auto']['cycles_total'] == 0
    assert st['auto']['metrics']['limits']['max_tasks'] == auto_mod.DEFAULT_MAX_TASKS
    assert st['auto']['metrics']['global_kill'] is False
    assert st['scenarios'] == {}
    assert isinstance(st['runs'], list) and isinstance(st['journal'], list)
    sec = st['security']
    assert sec['unknown_permission_default_level'] == 'critical'
    assert sec['policy_by_level']['critical'] == 'critical'
    assert isinstance(st['pending_confirmations'], list)
    assert st['targets'] == TARGETS
    auto_mod.set_auto_loop(None)


def test_autonomy_status_scenarios(tmp_path, monkeypatch):
    monkeypatch.setattr(auto_mod, 'AUTO_DIR', str(tmp_path / 'auto'))
    auto_mod.set_auto_loop(None)
    auto = auto_mod.get_auto_loop()
    data = auto._load()
    data['cycles']['c1'] = {'cycle_id': 'c1', 'status': 'done', 'mode': 'auto', 'started_ts': 1, 'finished_ts': 2}
    data['cycles']['c2'] = {'cycle_id': 'c2', 'status': 'failed', 'mode': 'auto', 'started_ts': 3}
    auto._save(data)
    st = autonomy_status()
    assert st['scenarios']['auto']['total'] == 2
    assert st['auto']['cycles_total'] == 2
    auto_mod.set_auto_loop(None)


def test_api_autonomy_and_permissions_read_only():
    client = build_app()
    r = client.get('/api/vibe/autonomy/status')
    assert r.status_code == 200
    d = r.json()
    assert d['success'] and d['domain'] == 'autonomy'
    assert 'auto' in d and 'scenarios' in d and 'security' in d and 'pending_confirmations' in d
    r2 = client.get('/api/security/permissions')
    assert r2.status_code == 200
    p = r2.json()
    assert p['success'] and p['unknown_permission_default_level'] == 'critical'
    assert p['classify_unknown_example'] == 'critical'
    assert p['classify_known_example'] == 'read'
    assert isinstance(p['pending_confirmations'], list)
