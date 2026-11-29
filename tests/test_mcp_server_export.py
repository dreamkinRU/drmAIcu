# -*- coding: utf-8 -*-
"""Lane15 MCP-SERVER (§8.3: R-079, issue #135): drmAIcu как MCP-сервер — экспорт ТОЛЬКО READ capabilities внешним MCP-клиентам.

- core/mcp/capability_export.py: mapping capability → MCP tool schema, обязательная классификация (export_class: только read, fail closed),
  свои tools drmai_* (диагностика, состояние обновлений read-only, repos READ через Gateway), redaction SEC-02 (secrets-модуль + redact_text).
- core/mcp/server.py: tools/list = Gateway READ + drmai_* READ; tools/call повторно классифицирует (fail closed: write/critical → -32602),
  ответ redacted, аудит в log/obs (в stdio — stderr, stdout только JSON-RPC).
- REST (read-only): GET /api/mcp/server/tools, GET /api/mcp/server/export; POST /api/mcp/rpc (streamable) — как внешний клиент (fake MCP client).
- fake MCP server из tests/mcp_fake_server.py (write_fake_server/fake_stdio_cfg) — внешний сервер в McpClientManager для e2e.
"""
import json
import os
import subprocess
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
from core.mcp import auth, capability_export  # noqa: E402
from core.mcp.client import McpClientManager, save_servers, servers_file  # noqa: E402
from core.mcp.server import McpServerCore  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
from mcp_fake_server import fake_stdio_cfg, write_fake_server  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


def _gw():
    gw = AE.CapabilityGateway(plugin_manager=lambda: None)
    gw.register(AE.AgentCapability('repos.status', 'repos.read',
                                  lambda p: {'ok': True, 'echo': p}, schema={'type': 'object'}, description='status'))
    gw.register(AE.AgentCapability('agent.secret.read', 'agent.read',
                                  lambda p: {'data': 'token=abcdef123456 and password=hunter2'}, schema={'type': 'object'},
                                  description='leaky read'))
    gw.register(AE.AgentCapability('agent.test.write', 'agent.test.write', lambda p: {'ok': True},
                                  schema={'type': 'object'}, description='write test'))
    return gw


# --- unit: классификация и реестр экспортируемых tools ---

def test_export_class_fail_closed():
    assert capability_export.export_class({'permission': 'repos.read'}) == 'read'
    assert capability_export.export_class({'permission': 'agent.read'}) == 'read'
    assert capability_export.export_class({'permission': 'repos.write'}) == 'blocked'
    assert capability_export.export_class({'permission': 'repos.remote.delete'}) == 'blocked'
    assert capability_export.export_class({'permission': 'no.such.permission'}) == 'blocked'
    assert capability_export.export_class({}) == 'blocked'
    assert auth.export_read_only('repos.read') is True
    assert auth.export_read_only('repos.sync') is False


def test_exported_tools_are_read_only_with_capability():
    tools = capability_export.exported_tools(gateway=_gw())
    names = [t['name'] for t in tools]
    for expected in ('drmai_diagnostics', 'drmai_updates_status', 'drmai_repos_status', 'drmai_repos_read_file'):
        assert expected in names
    for t in tools:
        assert t['cls'] == 'read'
        assert capability_export.export_class(t) == 'read'
        assert t['capability'] and t['permission']
        pub = capability_export.public_tool(t)
        assert pub['name'] == t['name'] and pub['cls'] == 'read' and 'handler' not in pub and 'ctx' not in pub
        assert pub['inputSchema'].get('type') == 'object'
    assert len(names) == len(set(names))


def test_call_export_tool_unknown_or_non_read_fail_closed():
    r = capability_export.call_export_tool('agent_test_write', {}, gateway=_gw())
    assert r['success'] is False and r['code'] == 'not_exported_read_only'
    r = capability_export.call_export_tool('no_such_tool', {}, gateway=_gw())
    assert r['success'] is False and r['code'] == 'not_exported_read_only'


def test_call_export_tool_diagnostics_updates_repos(tmp_path):
    gw = _gw()
    r = capability_export.call_export_tool('drmai_diagnostics', {}, gateway=gw)
    assert r['success'] is True and r['cls'] == 'read'
    diag = r['diagnostics']
    assert diag['server'] == 'drmAIcu' and diag['gateway']['available'] is True
    assert 'repos.status' in diag['gateway']['capabilities']
    r = capability_export.call_export_tool('drmai_updates_status', {}, gateway=gw)
    assert r['success'] is True and 'updates' in r
    assert 'versions' in r['updates']  # read-only из core/updater (running/installed/cached_remote или error-секция)
    r = capability_export.call_export_tool('drmai_repos_status', {'path': '/tmp/x'}, gateway=gw)
    assert r['success'] is True and r['result']['echo'] == {'path': '/tmp/x'} and r['capability'] == 'repos.status'


def test_call_export_tool_gateway_unavailable(monkeypatch):
    # gateway=None → fallback api.shared.get_engine(); engine без gateway → fail closed gateway_unavailable
    monkeypatch.setattr(shared, 'engine_obj', SimpleNamespace(gateway=None))
    r = capability_export.call_export_tool('drmai_repos_status', {'path': '/tmp/x'}, gateway=None)
    assert r['success'] is False and r['code'] == 'gateway_unavailable'


def test_redact_secrets_module_and_patterns(tmp_path):
    sdir = tmp_path / 'secrets'
    sdir.mkdir()
    (sdir / 'mcp.fake.secrets.json').write_text(json.dumps({'API_TOKEN': 'xK9mQ2wZ8vN4pL7s'}), encoding='utf-8')
    text = 'leak xK9mQ2wZ8vN4pL7s end; Authorization: Bearer abcdef123456; api_key=abc123xyz; url=http://user:pass@127.0.0.1:1/mcp'
    out = capability_export.redact(text, secrets_dir=str(sdir))
    assert 'xK9mQ2wZ8vN4pL7s' not in out and '***REDACTED***' in out  # secrets-модуль (mcp.* secrets store)
    assert 'abcdef123456' not in out and 'abc123xyz' not in out  # redact_text: bearer / api_key
    assert 'user:pass@' not in out  # URL userinfo
    assert capability_export.redact('') == ''
    assert capability_export.redact(None) is None


# --- McpServerCore: tools/list + tools/call (fail closed) ---

def test_server_tools_list_gateway_read_plus_own_read_only():
    core = McpServerCore(gateway=_gw(), export_own=True)
    tools = core.handle_message({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})['result']['tools']
    names = [t['name'] for t in tools]
    assert 'agent_context_read' in names and 'repos_status' in names  # Gateway READ capabilities
    assert 'drmai_diagnostics' in names and 'drmai_repos_status' in names  # свои READ tools (R-079)
    assert 'agent_test_write' not in names and 'agent_secret_read' in names
    assert all(t['inputSchema'].get('type') == 'object' for t in tools)
    assert all(not k.startswith('_') for t in tools for k in t)  # handler/ctx не утекают наружу


def test_server_tools_call_read_ok_write_fail_closed_and_result_redacted():
    core = McpServerCore(gateway=_gw(), export_own=True)
    r = core.handle_message({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                             'params': {'name': 'drmai_repos_status', 'arguments': {'path': '/tmp/r'}}})
    assert r['result']['isError'] is False
    assert '"ok": true' in r['result']['content'][0]['text']
    # ответ проходит redaction (SEC-02): secret/token из результата не утекают
    r = core.handle_message({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                             'params': {'name': 'agent_secret_read', 'arguments': {}}})
    text = r['result']['content'][0]['text']
    assert 'abcdef123456' not in text and 'hunter2' not in text and '***' in text
    # write/critical не экспортируются: fail closed
    r = core.handle_message({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                             'params': {'name': 'agent_test_write', 'arguments': {}}})
    assert r['error']['code'] == -32602 and 'read-only' in r['error']['message']
    r = core.handle_message({'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call',
                             'params': {'name': 'no_such', 'arguments': {}}})
    assert r['error']['code'] == -32602


def test_server_updates_status_tool_read_only():
    core = McpServerCore(gateway=_gw(), export_own=True)
    r = core.handle_message({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                             'params': {'name': 'drmai_updates_status', 'arguments': {}}})
    assert r['result']['isError'] is False
    assert '"updates"' in r['result']['content'][0]['text']


# --- fake MCP client: stdio subprocess (newline-delimited JSON-RPC) ---

def test_stdio_fake_mcp_client_export_read_only():
    code = (
        "import sys; sys.path.insert(0, %r);"
        "import agent_engine as AE;"
        "gw = AE.CapabilityGateway(plugin_manager=lambda: None);"
        "gw.register(AE.AgentCapability('repos.status', 'repos.read', lambda p: {'ok': True, 'echo': p}, schema={'type': 'object'}, description='status'));"
        "gw.register(AE.AgentCapability('agent.test.write', 'agent.test.write', lambda p: {'ok': True}, schema={'type': 'object'}, description='write'));"
        "from core.mcp.server import run_stdio;"
        "run_stdio(gateway=lambda: gw)" % BASE
    )
    proc = subprocess.Popen([sys.executable, '-c', code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding='utf-8')

    def rpc(msg):
        proc.stdin.write(json.dumps(msg) + '\n')
        proc.stdin.flush()
        return json.loads(proc.stdout.readline())

    try:
        r = rpc({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize'})
        assert r['result']['serverInfo']['name'] == 'drmAIcu'
        names = [t['name'] for t in rpc({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})['result']['tools']]
        assert 'drmai_diagnostics' in names and 'repos_status' in names
        assert 'agent_test_write' not in names  # WRITE не экспортируется
        r = rpc({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                 'params': {'name': 'drmai_repos_status', 'arguments': {'path': '/tmp/r'}}})
        assert r['result']['isError'] is False and '"ok": true' in r['result']['content'][0]['text']
        r = rpc({'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call',
                 'params': {'name': 'agent_test_write', 'arguments': {}}})
        assert r['error']['code'] == -32602  # fail closed
        proc.stdin.write('garbage\n')
        proc.stdin.flush()
        assert json.loads(proc.stdout.readline())['error']['code'] == -32700
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        err = proc.stderr.read()
        assert 'AUDIT' in err  # в stdio-режиме аудит — в stderr, stdout остаётся чистым JSON-RPC


# --- e2e REST: read-only /api/mcp/server/* + /api/mcp/rpc как внешний MCP-клиент ---

class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu mcp-server export e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    gw = AE.CapabilityGateway(plugin_manager=lambda: None)
    gw.register(AE.AgentCapability('repos.status', 'repos.read',
                                  lambda p: {'ok': True, 'echo': p}, schema={'type': 'object'}, description='status'))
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


def test_rest_server_tools_and_export_read_only(env):
    client, manager, gw = env
    client.post('/api/mcp/servers/fake/start', headers=GOOD_ORIGIN)
    r = client.get('/api/mcp/server/tools')
    data = r.json()
    assert data['success'] is True and data['read_only'] is True
    names = [t['name'] for t in data['tools']]
    assert 'drmai_diagnostics' in names and 'drmai_updates_status' in names and 'drmai_repos_status' in names
    assert 'mcp_fake_read_file' in names  # внешний fake MCP-server (mcp_fake_server.py) → READ capability → tool
    assert 'mcp_fake_write_file' not in names and 'mcp_fake_delete_everything' not in names
    assert all(t['cls'] == 'read' for t in data['tools'])
    assert data['tools_count'] == len(data['tools'])
    r = client.get('/api/mcp/server/export')
    exp = r.json()
    assert exp['success'] is True and exp['read_only'] is True and exp['server_name'] == 'drmAIcu'
    assert exp['transports']['stdio']['args'] == ['-m', 'core.mcp.server']
    assert exp['transports']['http'] == {'rpc': '/api/mcp/rpc', 'sse': '/api/mcp/sse'}
    assert exp['ide_config']['mcpServers']['drmAIcu']['command'] == 'python'
    assert exp['tools_count'] == len(exp['tool_names']) and 'drmai_diagnostics' in exp['tool_names']
    assert exp['identity']['principal'] == 'drmAIcu-local'


def test_rpc_streamable_as_external_client_read_only_fail_closed(env):
    client, manager, gw = env
    client.post('/api/mcp/servers/fake/start', headers=GOOD_ORIGIN)
    # mutating без Origin → 403 (origin-guard SEC-01)
    r = client.post('/api/mcp/rpc', content=json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}),
                    headers={'Content-Type': 'application/json'})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    # tools/list как внешний MCP-клиент
    r = client.post('/api/mcp/rpc', content=json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}),
                    headers={**GOOD_ORIGIN, 'Content-Type': 'application/json'})
    names = [t['name'] for t in r.json()['result']['tools']]
    assert 'drmai_diagnostics' in names and 'mcp_fake_read_file' in names
    assert 'mcp_fake_write_file' not in names
    # tools/call своего READ tool
    r = client.post('/api/mcp/rpc', content=json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                    'params': {'name': 'drmai_repos_status', 'arguments': {'path': '/tmp/r'}}}),
                    headers={**GOOD_ORIGIN, 'Content-Type': 'application/json'})
    assert r.json()['result']['isError'] is False and '"ok": true' in r.json()['result']['content'][0]['text']
    # tools/call write/critical tool внешнего сервера → fail closed (-32602, не экспортируется)
    r = client.post('/api/mcp/rpc', content=json.dumps({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                    'params': {'name': 'mcp_fake_write_file', 'arguments': {}}}),
                    headers={**GOOD_ORIGIN, 'Content-Type': 'application/json'})
    assert r.json()['error']['code'] == -32602
