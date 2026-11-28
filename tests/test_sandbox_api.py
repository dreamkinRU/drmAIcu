# -*- coding: utf-8 -*-
"""Lane5 SANDBOX (issue #116, R-060/R-061): e2e REST-тесты api/routes_sandbox.py (slim-окружение, без nicegui).

Тот же wiring, что в main.py: FastAPI() + local_origin_guard + plugin_router + ALL_ROUTERS (с sandbox_router).
Read-only GET 200; mutating без Origin -> 403 origin_required; с loopback-Origin -> 200;
verify fail closed на missing path; check deny -> violation + counter sandbox_violations_blocked;
policy/allow CRITICAL: без token -> confirmation_required, с token -> applied. Runtime изолирован в tmp_path.

Запуск: python -m pytest tests/test_sandbox_api.py -q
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
from core import obs as _obs  # noqa: E402
from core import sandbox as _sb  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu sandbox e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


@pytest.fixture()
def tmp_runtime(tmp_path, monkeypatch):
    import guards
    monkeypatch.setattr(_sb, 'POLICY_PATH', str(tmp_path / 'policy.json'))
    monkeypatch.setattr(_sb, 'VIOLATIONS_PATH', str(tmp_path / 'violations.jsonl'))
    monkeypatch.setattr('api.routes_sandbox._sb', _sb)
    return tmp_path, guards


def test_sandbox_router_in_all_routers():
    import api
    assert any(getattr(r, 'prefix', '') == '' for r in api.ALL_ROUTERS)
    paths = set()
    for r in api.ALL_ROUTERS:
        for route in getattr(r, 'routes', []):
            paths.add(getattr(route, 'path', ''))
    for ep in ('/api/sandbox/status', '/api/sandbox/policy', '/api/sandbox/violations', '/api/sandbox/metrics',
               '/api/sandbox/verify', '/api/sandbox/check', '/api/sandbox/policy/allow'):
        assert ep in paths, ep


def test_read_only_endpoints_ok(client, tmp_runtime):
    for ep in ('/api/sandbox/status', '/api/sandbox/policy', '/api/sandbox/violations?limit=10', '/api/sandbox/metrics?limit=20'):
        r = client.get(ep)
        assert r.status_code == 200, ep
        body = r.json()
        assert body['success'] is True, ep
    status = client.get('/api/sandbox/status').json()
    assert 'runtime' in status and 'sandbox' in status['runtime'] and 'policy' in status
    assert status['targets']['metric'] == 'sandbox_violations_blocked'


def test_mutating_rejected_without_origin(client, tmp_runtime):
    for ep in ('/api/sandbox/verify', '/api/sandbox/check', '/api/sandbox/policy/allow'):
        r = client.post(ep, json={'path': 'x', 'kind': 'network', 'target': 'x', 'value': 'x'})
        assert r.status_code == 403, ep
        assert r.json()['code'] == 'origin_required', ep


def test_verify_fail_closed_missing_path(client, tmp_runtime):
    r = client.post('/api/sandbox/verify', json={'path': '/nonexistent/pkg.zip'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    body = r.json()
    assert body['success'] is True
    v = body['verification']
    assert set(v.keys()) == {'ok', 'reason', 'signer', 'hash'}
    assert v['ok'] is False and 'not found' in v['reason']


def test_verify_signed_package_ok_and_violation_on_fail(client, tmp_runtime):
    tmp_path, _guards = tmp_runtime
    p = tmp_path / 'pkg.py'
    p.write_text('print(1)', encoding='utf-8')
    (tmp_path / 'pkg.py.sig').write_text('release\n', encoding='utf-8')
    r = client.post('/api/sandbox/verify', json={'path': str(p)}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['verification']['ok'] is True
    assert r.json()['verification']['signer'] == 'release'
    r2 = client.post('/api/sandbox/verify', json={'path': str(tmp_path / 'nope')}, headers=GOOD_ORIGIN)
    assert r2.json()['verification']['ok'] is False
    vs = client.get('/api/sandbox/violations?limit=10').json()['violations']
    assert any(v['kind'] == 'verify_failed' for v in vs)


def test_check_deny_records_violation_and_counter(client, tmp_runtime):
    r = client.post('/api/sandbox/check', json={'kind': 'network', 'target': 'evil.example.org'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    body = r.json()
    assert body['success'] is True and body['allowed'] is False and body['kind'] == 'network'
    vs = client.get('/api/sandbox/violations?limit=10').json()['violations']
    assert any(v['kind'] == 'network_blocked' and v['target'] == 'evil.example.org' for v in vs)
    snap = client.get('/api/sandbox/metrics?limit=20').json()
    assert any(k.startswith('sandbox_violations_blocked') for k in snap['counters'])


def test_check_allow_after_confirmed_policy_allow(client, tmp_runtime):
    tmp_path, guards = tmp_runtime
    guards.atomic_write_json(str(tmp_path / 'policy.json'), guards.storage_envelope('core/sandbox', {
        'network': ['example.com']}))
    r = client.post('/api/sandbox/check', json={'kind': 'network', 'target': 'api.example.com'}, headers=GOOD_ORIGIN)
    assert r.json()['allowed'] is True
    r2 = client.post('/api/sandbox/check', json={'kind': 'network', 'target': 'other.org'}, headers=GOOD_ORIGIN)
    assert r2.json()['allowed'] is False


def test_policy_allow_critical_requires_confirmation_then_applies(client, tmp_runtime):
    r = client.post('/api/sandbox/policy/allow', json={'kind': 'network', 'value': 'newhost.dev'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    body = r.json()
    assert body['status'] == 'confirmation_required' and body['confirmation']['id']
    token = body['confirmation']['id']
    r2 = client.post('/api/sandbox/policy/allow',
                     json={'kind': 'network', 'value': 'newhost.dev', 'confirmation_token': 'bogus'}, headers=GOOD_ORIGIN)
    assert r2.status_code == 409 and r2.json()['code'] == 'confirmation_invalid'
    r3 = client.post('/api/sandbox/policy/allow',
                     json={'kind': 'network', 'value': 'newhost.dev', 'confirmation_token': token}, headers=GOOD_ORIGIN)
    assert r3.status_code == 200 and r3.json()['status'] == 'applied'
    assert 'newhost.dev' in r3.json()['policy']['network']
    pol = client.get('/api/sandbox/policy').json()['policy']
    assert 'newhost.dev' in pol['network']
    r4 = client.post('/api/sandbox/check', json={'kind': 'network', 'target': 'newhost.dev'}, headers=GOOD_ORIGIN)
    assert r4.json()['allowed'] is True
    r5 = client.post('/api/sandbox/policy/allow',
                     json={'kind': 'network', 'value': 'newhost.dev', 'confirmation_token': token}, headers=GOOD_ORIGIN)
    assert r5.status_code == 409


def test_policy_allow_bad_request(client, tmp_runtime):
    r = client.post('/api/sandbox/policy/allow', json={'kind': 'bogus', 'value': 'x'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400
    r2 = client.post('/api/sandbox/check', json={'kind': 'bogus', 'target': 'x'}, headers=GOOD_ORIGIN)
    assert r2.status_code == 400
    r3 = client.post('/api/sandbox/verify', json={'path': '  '}, headers=GOOD_ORIGIN)
    assert r3.status_code == 400


def test_security_audit_lists_sandbox_mutating(client, tmp_runtime):
    r = client.get('/api/security/audit')
    assert r.status_code == 200
    mutating = {m['path'] for m in r.json()['mutating_api']}
    for ep in ('/api/sandbox/verify', '/api/sandbox/check', '/api/sandbox/policy/allow'):
        assert ep in mutating, ep
