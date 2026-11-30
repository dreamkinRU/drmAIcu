# -*- coding: utf-8 -*-
"""lane43 R-121 (issue #191): доменный статус MCP — core/mcp/domain.py + GET /api/mcp/domain/status (read-only, без side-effects)."""
import os
import sys
import tempfile

from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api import routes_mcp  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core.mcp.client import McpClientManager, save_servers, servers_file  # noqa: E402
from core.mcp.domain import mcp_domain_status  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu lane43 e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return TestClient(_LoopbackClient(app))


def _seed_server(td):
    save_servers([{
        'id': 'demo', 'name': 'Demo', 'transport': 'stdio', 'enabled': False,
        'command': 'python', 'args': ['-c', 'pass'],
    }], servers_file(td))


def test_mcp_domain_status_shape():
    with tempfile.TemporaryDirectory() as td:
        _seed_server(td)
        m = McpClientManager(data_dir=td)
        st = mcp_domain_status(m)
        assert st['domain'] == 'mcp'
        assert st['servers_total'] == 1 and st['servers_running'] == 0
        srv = st['servers'][0]
        assert srv['id'] == 'demo' and srv['state'] == 'stopped'
        assert 'config' not in srv and 'secrets_keys' not in srv  # секреты не раскрываем
        assert st['capabilities_registered'] == 0
        assert 'mcp_tool_call_latency_p50_ms_max' in st['targets']
        assert 'counters' in st['obs'] and 'resources' in st


def test_mcp_domain_status_capability_mapping():
    with tempfile.TemporaryDirectory() as td:
        m = McpClientManager(data_dir=td)

        class _Conn:
            state = 'running'
            tools = [{'name': 'read_file'}, {'name': 'write_file'}]
            cfg = {}
            id = 'demo'
        m._conns['demo'] = _Conn()
        m.list_tools = lambda: [{'server': 'demo', 'name': 'read_file'}, {'server': 'demo', 'name': 'write_file'}]
        st = mcp_domain_status(m)
        assert st['tools_total'] == 2
        caps = {c['capability'] for c in st['capabilities_mapping']}
        assert caps == {'mcp.demo.read_file', 'mcp.demo.write_file'}


def test_api_mcp_domain_status_read_only():
    with tempfile.TemporaryDirectory() as td:
        _seed_server(td)
        routes_mcp.set_mcp_manager(McpClientManager(data_dir=td))
        client = build_app()
        r = client.get('/api/mcp/domain/status')
        assert r.status_code == 200
        d = r.json()
        assert d['success'] and d['domain'] == 'mcp'
        assert d['servers'][0]['id'] == 'demo'
        assert d['servers'][0]['state'] == 'stopped'  # read-only: не запустил сервер
        assert 'capabilities_mapping' in d and 'targets' in d
        routes_mcp.set_mcp_manager(None)
