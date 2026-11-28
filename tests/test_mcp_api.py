# -*- coding: utf-8 -*-
"""MCP-01..04 (R-042..R-045): e2e REST /api/mcp/* — тот же wiring, что в main.py (guard-middleware + ALL_ROUTERS),
origin-guard SEC-01 (mutating без Origin → 403 origin_required), start/stop/health fake stdio MCP-server,
tools/call через Gateway (confirmation flow через /api/agents/capabilities/confirmations), permissions PUT,
export, metrics, streamable /api/mcp/rpc, SSE /api/mcp/sse, /api/security/audit покрывает /api/mcp."""
import json
import os
import sys
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_engine as AE  # noqa: E402
from api import ALL_ROUTERS  # noqa: E402
from api import routes_mcp  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
import api.shared as shared  # noqa: E402
from core.mcp.client import McpClientManager, save_servers, servers_file  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
from mcp_fake_server import fake_stdio_cfg, write_fake_server  # noqa: E402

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
    app = FastAPI(title='drmAIcu mcp e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    gw = AE.CapabilityGateway(plugin_manager=lambda: None)
    engine_stub = SimpleNamespace(
        gateway=gw,
        list_capabilities=lambda: gw.list_capabilities(),
        execute_capability=lambda cid, params=None, confirmation_token=None: gw.execute(cid, params=params, confirmation_token=confirmation_token),
        decide_capability_confirmation=lambda cid, approve: gw.decide(cid, approve),
    )
    monkeypatch.setattr(shared, 'engine_obj', engine_stub)
    manager = McpClientManager(data_dir=str(tmp_path), gateway=gw)
    server_path = write_fake_server(tmp_path)
    save_servers([fake_stdio_cfg(server_path)], servers_file(str(tmp_path)))
    routes_mcp.set_mcp_manager(manager)
    client = TestClient(build_app(), base_url='http://localhost:8080')
    yield client, manager, gw
    routes_mcp.set_mcp_manager(None)
    monkeypatch.setattr(shared, 'engine_obj', None)


def test_servers_listed_and_mutating_requires_origin(env):
    client, manager, gw = env
    r = client.get('/api/mcp/servers')
    assert r.status_code == 200 and r.json()['success'] is True
    assert r.json()['servers'][0]['id'] == 'fake' and r.json()['servers'][0]['state'] == 'stopped'
    r = client.post('/api/mcp/servers/fake/start')
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    r = client.post('/api/mcp/servers/fake/start', headers={'Origin': 'https://evil.example', 'Sec-Fetch-Site': 'cross-site'})
    assert r.status_code == 403


def test_start_tools_call_read_and_confirmation_flow(env):
    client, manager, gw = env
    r = client.post('/api/mcp/servers/fake/start', headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True and r.json()['state'] == 'running'
    tools = client.get('/api/mcp/tools').json()['tools']
    by_cap = {t['capability']: t for t in tools}
    assert by_cap['mcp.fake.read_file']['level'] == 'read'
    assert by_cap['mcp.fake.write_file']['level'] == 'write'
    assert by_cap['mcp.fake.delete_everything']['level'] == 'critical'
    r = client.post('/api/mcp/tools/call', headers=GOOD_ORIGIN,
                    json={'server': 'fake', 'tool': 'read_file', 'params': {'path': 'README.md'}})
    assert r.json()['success'] is True and r.json()['status'] == 'done'
    r = client.post('/api/mcp/tools/call', headers=GOOD_ORIGIN,
                    json={'server': 'fake', 'tool': 'write_file', 'params': {'path': 'a.txt'}})
    assert r.json()['status'] == 'confirmation_required'
    cid = r.json()['confirmation']['id']
    r = client.post('/api/agents/capabilities/confirmations/%s' % cid, headers=GOOD_ORIGIN, json={'approve': True})
    assert r.json()['success'] is True and r.json()['status'] == 'done'
    h = client.get('/api/mcp/servers/fake/health')
    assert h.json()['healthy'] is True and isinstance(h.json()['latency_ms'], int)
    r = client.post('/api/mcp/servers/fake/stop', headers=GOOD_ORIGIN)
    assert r.json()['success'] is True
    assert client.get('/api/mcp/tools').json()['tools'] == []


def test_permissions_get_put_persist(env):
    client, manager, gw = env
    client.post('/api/mcp/servers/fake/start', headers=GOOD_ORIGIN)
    r = client.get('/api/mcp/permissions')
    data = r.json()
    assert data['success'] is True and data['identity']['principal'] == 'drmAIcu-local'
    assert 'auth_bridging' in data['threat_model']
    rows = {row['tool']: row for row in data['rows']}
    assert rows['write_file']['cls'] == 'write' and rows['write_file']['synced'] is True
    r = client.put('/api/mcp/permissions', headers=GOOD_ORIGIN,
                   json={'server': 'fake', 'tool_permissions': {'write_file': 'critical'}})
    assert r.status_code == 200 and r.json()['success'] is True
    caps = {c['id']: c for c in gw.list_capabilities()}
    assert caps['mcp.fake.write_file']['level'] == 'critical'
    r = client.put('/api/mcp/permissions', headers=GOOD_ORIGIN,
                   json={'server': 'fake', 'tool_permissions': {'write_file': 'bogus'}})
    assert r.status_code == 422
    r = client.put('/api/mcp/permissions', json={'server': 'fake', 'tool_permissions': {'a': 'read'}})
    assert r.status_code == 403


def test_export_metrics_overview_and_config_path(env):
    client, manager, gw = env
    exp = client.get('/api/mcp/export').json()
    assert exp['ide_config']['mcpServers']['drmAIcu']['args'] == ['-m', 'core.mcp.server']
    m = client.get('/api/mcp/metrics').json()
    assert m['success'] is True and m['target_p50_ms'] == 150 and m['mcp_tool_call_count'] >= 0
    cp = client.get('/api/mcp/config-path').json()
    assert cp['success'] is True and cp['servers_file'].endswith(os.path.join('data', 'mcp', 'servers.json'))
    ov = client.get('/api/mcp/overview').json()
    assert ov['success'] is True and ov['servers'][0]['state'] == 'running'


def test_rpc_streamable_and_sse_and_audit_coverage(env):
    client, manager, gw = env
    r = client.post('/api/mcp/rpc', content=json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize'}),
                    headers={'Content-Type': 'application/json'})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    r = client.post('/api/mcp/rpc', content=json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize'}),
                    headers={**GOOD_ORIGIN, 'Content-Type': 'application/json'})
    assert r.json()['result']['serverInfo']['name'] == 'drmAIcu'
    r = client.post('/api/mcp/rpc', content='{broken',
                    headers={**GOOD_ORIGIN, 'Content-Type': 'application/json'})
    assert r.json()['error']['code'] == -32700
    r = client.post('/api/mcp/rpc', content=json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}),
                    headers={**GOOD_ORIGIN, 'Content-Type': 'application/json'})
    assert isinstance(r.json()['result']['tools'], list)
    with client.stream('GET', '/api/mcp/sse') as r:
        assert r.status_code == 200
        assert 'text/event-stream' in r.headers['content-type']
        first = next(r.iter_text())
        assert 'event: endpoint' in first and '/api/mcp/rpc' in first
    audit = client.get('/api/security/audit').json()
    paths = {m['path'] for m in audit['mutating_api']}
    assert '/api/mcp/tools/call' in paths and '/api/mcp/permissions' in paths
    assert any(p.startswith('/api/mcp/servers/') for p in paths)
