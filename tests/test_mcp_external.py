# -*- coding: utf-8 -*-
"""Lane13 MCP2 (issue #128, §8.3: R-077/R-078) — внешние MCP-серверы: servers.json envelope (STORAGE_CONTRACT §8.1),
секреты через core/plugins/secrets.py (mcp.<sid>, redaction SEC-02), stdio + HTTP/SSE launch/stop/restart/health_all,
SSRF-guard (guards.validate_url + loopback + allowed_hosts), CRUD, e2e REST (origin-guard SEC-01)."""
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
from core.mcp import external as ext  # noqa: E402
from core.mcp.client import McpClientManager, load_servers, save_servers, servers_file, validate_server_cfg  # noqa: E402
from core.mcp.transports import HttpTransport, McpTransportError, validate_mcp_url  # noqa: E402
from mcp_fake_server import FakeHttpMcpServer, fake_stdio_cfg, write_fake_server  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}
SECRET_VAL = 's3cr3t-value-987'


def _gw():
    return AE.CapabilityGateway(plugin_manager=lambda: None)


def _manager(tmp_path, with_fake=True):
    data_dir = str(tmp_path / 'mcp')
    secrets = ext.McpSecrets(str(tmp_path / 'plugins' / 'secrets'))
    m = McpClientManager(data_dir=data_dir, gateway=_gw(), secrets=secrets)
    path = write_fake_server(tmp_path) if with_fake else None
    if with_fake:
        save_servers([fake_stdio_cfg(path)], servers_file(data_dir))
    return m, secrets, path


# ---------------------------------------------------------------- store (envelope)

def test_servers_file_envelope_roundtrip_legacy_and_fail_closed(tmp_path):
    path = str(tmp_path / 'servers.json')
    ext.write_servers_file([{'id': 'a', 'transport': 'stdio', 'command': 'x', 'state': 'running', '_resolved_env': {}}], path)
    with open(path, 'r', encoding='utf-8') as f:
        raw = json.load(f)
    assert raw['owner'] == 'mcp' and raw['schema_version'] == 1 and raw['data']['servers'][0]['id'] == 'a'
    assert 'state' not in raw['data']['servers'][0] and '_resolved_env' not in raw['data']['servers'][0]
    r = ext.read_servers_file(path)
    assert r['state'] == 'OK' and len(r['servers']) == 1 and r['legacy'] is False
    # legacy top-level читается (миграция при записи)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'schema_version': 1, 'servers': [{'id': 'old'}]}, f)
    r = ext.read_servers_file(path)
    assert r['state'] == 'OK' and r['legacy'] is True and r['servers'][0]['id'] == 'old'
    # unknown schema_version — fail closed, no downgrade, запись заблокирована
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'owner': 'mcp', 'schema_version': 99, 'data': {'servers': []}}, f)
    r = ext.read_servers_file(path)
    assert r['state'] == 'UNKNOWN_SCHEMA' and r['servers'] == []
    with pytest.raises(ValueError):
        ext.write_servers_file([], path)
    # corrupt — fail closed
    with open(path, 'w', encoding='utf-8') as f:
        f.write('{broken')
    assert ext.read_servers_file(path)['state'] == 'CORRUPT'
    assert ext.read_servers_file(str(tmp_path / 'missing.json'))['state'] == 'MISSING'
    # client save/load поверх envelope
    save_servers([{'id': 'b', 'transport': 'stdio', 'command': 'y'}], path)
    with open(path, 'r', encoding='utf-8') as f:
        assert json.load(f)['owner'] == 'mcp'
    assert load_servers(path)['servers'][0]['id'] == 'b'


def test_client_load_servers_fail_closed_on_unknown_schema(tmp_path):
    path = str(tmp_path / 'servers.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'owner': 'mcp', 'schema_version': 42, 'data': {'servers': [{'id': 'x'}]}}, f)
    assert load_servers(path) == {'servers': [], 'errors': {}}
    m, _, _ = _manager(tmp_path, with_fake=False)
    assert m.list_servers() == []


# ---------------------------------------------------------------- secrets resolve

def test_resolve_ref_secrets_store_first_then_os_env(tmp_path):
    secrets = ext.McpSecrets(str(tmp_path / 'secrets'))
    secrets.set('fake', 'API_TOKEN', SECRET_VAL)
    v, src = ext.resolve_ref({'secret': 'API_TOKEN'}, 'fake', secrets, os_env={'API_TOKEN': 'os-value'})
    assert v == SECRET_VAL and src == 'secrets'
    v, src = ext.resolve_ref('${OS_ONLY}', 'fake', secrets, os_env={'OS_ONLY': 'os-val'})
    assert v == 'os-val' and src == 'os_env'
    assert ext.resolve_ref({'secret': 'NOT_SET_XYZ'}, 'fake', secrets, os_env={}) == (None, None)
    assert ext.resolve_ref('plain', 'fake', secrets) == ('plain', 'literal')
    assert ext.resolve_ref({'secret': 'bad key!'}, 'fake', secrets) == (None, None)
    assert ext.resolve_ref(5, 'fake', secrets) == (None, None)
    env, resolved, sources = ext.resolve_env_map({'A': {'secret': 'API_TOKEN'}, 'B': '${OS_ONLY}', 'C': 'lit'}, 'fake', secrets, os_env={'OS_ONLY': 'o'})
    assert env['A'] == SECRET_VAL and env['B'] == 'o' and env['C'] == 'lit'
    assert set(resolved) == {'A', 'B'} and sources['A'] == 'secrets' and sources['B'] == 'os_env'
    headers, hres = ext.resolve_headers_map({'Authorization': {'secret': 'API_TOKEN'}, 'X-Bad Name': 'v', 'X-Lit': 'y'}, 'fake', secrets)
    assert headers == {'Authorization': SECRET_VAL, 'X-Lit': 'y'} and hres == ['Authorization', 'X-Lit']


# ---------------------------------------------------------------- stdio + secrets env (R-077)

def test_stdio_server_env_resolved_from_secrets_and_redacted_in_api(tmp_path):
    m, secrets, _ = _manager(tmp_path)
    ops = ext.ExternalServerOps(m, secrets=secrets)
    secrets.set('fake', 'API_TOKEN', SECRET_VAL)
    cfg = fake_stdio_cfg(write_fake_server(tmp_path), sid='fake', env={'API_KEY': {'secret': 'API_TOKEN'}, 'PLAIN': 'x'})
    r = ops.upsert_server(cfg, autostart=True)
    assert r['success'] is True and r['start']['state'] == 'running'
    try:
        conn = m._conns['fake']
        assert conn._resolved_env()['API_KEY'] == SECRET_VAL
        assert conn._resolved_env()['PLAIN'] == 'x'
        result = conn.call_tool('read_file', {'path': 'README.md'})
        echo = json.loads(result['content'][0]['text'])
        assert echo['env_api_key'] == SECRET_VAL
        srv = next(s for s in m.list_servers() if s['id'] == 'fake')
        assert srv['secrets_keys'] == ['API_TOKEN']
        assert srv['config']['env'] == {'API_KEY': '***', 'PLAIN': '***'}
        assert SECRET_VAL not in json.dumps(m.list_servers())
        assert SECRET_VAL not in json.dumps(r['server'])
        assert SECRET_VAL not in conn._redact('leak %s' % SECRET_VAL)
        assert '***REDACTED***' in conn._redact('leak %s' % SECRET_VAL)
    finally:
        m.stop_server('fake')


# ---------------------------------------------------------------- HTTP/SSE + headers + health (R-078)

def test_http_streamable_headers_from_secrets_restart_health_all(tmp_path):
    m, secrets, _ = _manager(tmp_path, with_fake=False)
    ops = ext.ExternalServerOps(m, secrets=secrets)
    secrets.set('web', 'TOK', 'Bearer ' + SECRET_VAL)
    with FakeHttpMcpServer() as srv:
        cfg = {'id': 'web', 'name': 'web mcp', 'transport': 'streamable', 'url': srv.url,
               'headers': {'Authorization': {'secret': 'TOK'}}, 'enabled': True, 'timeout_sec': 5}
        r = ops.upsert_server(cfg, autostart=True)
        assert r['success'] is True and r['start']['state'] == 'running'
        conn = m._conns['web']
        assert conn._resolved_headers() == {'Authorization': 'Bearer ' + SECRET_VAL}
        res = conn.call_tool('anything', {})
        assert res['authorization'] == 'Bearer ' + SECRET_VAL
        h = m.health_server('web')
        assert h['healthy'] is True and isinstance(h['latency_ms'], int)
        r2 = m.restart_server('web')
        assert r2['success'] is True and r2['state'] == 'running'
        ha = ops.health_all()
        assert ha['success'] is True and ha['servers']['web']['healthy'] is True
        srv_row = next(s for s in m.list_servers() if s['id'] == 'web')
        assert srv_row['config']['headers'] == {'Authorization': '***'}
        assert SECRET_VAL not in json.dumps(m.list_servers())
        assert srv_row['secrets_keys'] == ['TOK']
        m.stop_server('web')


def test_sse_transport_kind_via_ops(tmp_path):
    m, secrets, _ = _manager(tmp_path, with_fake=False)
    with FakeHttpMcpServer() as srv:
        cfg = {'id': 'sse1', 'transport': 'sse', 'url': srv.url, 'timeout_sec': 5}
        save_servers([cfg], servers_file(m.data_dir))
        r = m.start_server('sse1')
        assert r['success'] is True and r['state'] == 'running'
        assert m.health_server('sse1')['healthy'] is True
        m.stop_server('sse1')


# ---------------------------------------------------------------- SSRF-guard

def test_validate_mcp_url_loopback_and_allowed_hosts():
    assert validate_mcp_url('http://127.0.0.1:9000/mcp')[0] is True
    assert validate_mcp_url('http://[::1]:9000/mcp')[0] is True
    assert validate_mcp_url('http://localhost:9000/mcp', allowed_hosts=['localhost'])[0] is True
    assert validate_mcp_url('http://127.0.0.1:9000/mcp', allowed_hosts=['127.0.0.1'])[0] is True
    ok, why = validate_mcp_url('http://127.0.0.1:9000/mcp', allowed_hosts=['localhost'])
    assert ok is False and 'allowlist' in why
    assert validate_mcp_url('http://169.254.169.254/latest')[0] is False
    assert validate_mcp_url('http://192.0.2.1/mcp')[0] is False
    assert validate_mcp_url('ftp://127.0.0.1/x')[0] is False
    assert validate_mcp_url('http://user:pass@127.0.0.1/x')[0] is False
    with pytest.raises(McpTransportError) as ei:
        HttpTransport('http://10.0.0.5/mcp', kind='streamable', allowed_hosts=['10.0.0.5'])
    assert ei.value.code == 'url_rejected'
    _, errors = validate_server_cfg({'id': 'bad', 'transport': 'sse', 'url': 'http://169.254.169.254/x'})
    assert errors and 'url' in errors[0]
    cfg, errors = validate_server_cfg({'id': 'ok1', 'transport': 'sse', 'url': 'http://127.0.0.1:9000/mcp', 'allowed_hosts': ['127.0.0.1']})
    assert not errors and cfg['allowed_hosts'] == ['127.0.0.1']
    _, errors = validate_server_cfg({'id': 'ok2', 'transport': 'streamable', 'url': 'http://127.0.0.1:9000/mcp',
                                     'headers': {'Authorization': {'secret': 'T'}, 'Bad Header': 'x', 'X': 5}})
    assert any('Bad Header' in e for e in errors) and any('headers[X]' in e for e in errors)


# ---------------------------------------------------------------- ops CRUD + secrets

def test_ops_crud_and_secrets_write_only(tmp_path):
    m, secrets, _ = _manager(tmp_path, with_fake=False)
    server_path = write_fake_server(tmp_path)
    ops = ext.ExternalServerOps(m, secrets=secrets)
    bad = ops.upsert_server({'id': 'Bad ID', 'transport': 'stdio'})
    assert bad['success'] is False and bad['code'] == 'invalid_config'
    r = ops.upsert_server(fake_stdio_cfg(server_path, sid='fake', name='first'), autostart=True)
    assert r['success'] is True and r['replaced'] is False and r['start']['state'] == 'running'
    r2 = ops.upsert_server({'id': 'fake', 'name': 'second', 'transport': 'stdio', 'command': sys.executable, 'args': [server_path]}, autostart=False)
    assert r2['success'] is True and r2['replaced'] is True
    saved = load_servers(servers_file(m.data_dir))
    cfg = next(c for c in saved['servers'] if c['id'] == 'fake')
    assert cfg['name'] == 'second' and cfg['command'] == sys.executable
    m.stop_server('fake')
    en = ops.set_enabled('fake', False)
    assert en['success'] is True and en['enabled'] is False
    assert load_servers(servers_file(m.data_dir))['servers'][0]['enabled'] is False
    # secrets — write-only
    assert ops.secret_keys('fake') == []
    r = ops.set_secrets('fake', {'API_TOKEN': SECRET_VAL})
    assert r['success'] is True and r['keys'] == ['API_TOKEN'] and SECRET_VAL not in json.dumps(r)
    assert ops.secret_keys('fake') == ['API_TOKEN']
    assert secrets.get('fake', 'API_TOKEN') == SECRET_VAL
    assert ops.set_secrets('fake', {})['code'] == 'invalid_params'
    assert ops.set_secrets('fake', {'bad key!': 'x'})['code'] == 'invalid_params'
    assert ops.set_secrets('nope', {'A': 'b'})['code'] == 'unknown_server'
    assert ops.secret_keys('nope') is None
    r = ops.delete_secret('fake', 'API_TOKEN')
    assert r['success'] is True and r['keys'] == []
    rm = ops.remove_server('fake')
    assert rm['success'] is True and rm['removed'] == 'fake'
    assert m.list_servers() == []
    assert ops.remove_server('fake')['code'] == 'unknown_server'


# ---------------------------------------------------------------- e2e REST

class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def _build_app():
    app = FastAPI(title='drmAIcu mcp2 e2e')
    app.middleware('http')(local_origin_guard)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    gw = _gw()
    engine_stub = SimpleNamespace(
        gateway=gw,
        list_capabilities=lambda: gw.list_capabilities(),
        execute_capability=lambda cid, params=None, confirmation_token=None: gw.execute(cid, params=params, confirmation_token=confirmation_token),
        decide_capability_confirmation=lambda cid, approve: gw.decide(cid, approve),
    )
    monkeypatch.setattr(shared, 'engine_obj', engine_stub)
    m, secrets, server_path = _manager(tmp_path)
    routes_mcp.set_mcp_manager(m)
    client = TestClient(_build_app(), base_url='http://localhost:8080')
    yield client, m, secrets, server_path
    routes_mcp.set_mcp_manager(None)
    monkeypatch.setattr(shared, 'engine_obj', None)


def test_external_servers_e2e_rest(env):
    client, m, secrets, server_path = env
    # mutating без Origin → 403 origin_required (SEC-01)
    r = client.post('/api/mcp/servers', json={'id': 'x', 'transport': 'stdio', 'command': 'y'})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    # invalid config → 422
    r = client.post('/api/mcp/servers', headers=GOOD_ORIGIN, json={'id': 'Bad', 'transport': 'stdio'})
    assert r.status_code == 422 and r.json()['code'] == 'invalid_config'
    # upsert + autostart (stdio fake)
    r = client.post('/api/mcp/servers', headers=GOOD_ORIGIN,
                    json={'id': 'fake', 'transport': 'stdio', 'command': sys.executable, 'args': [server_path],
                          'env': {'API_KEY': {'secret': 'API_TOKEN'}}, 'autostart': True, 'timeout_sec': 10})
    assert r.status_code == 200 and r.json()['success'] is True and r.json()['start']['state'] == 'running'
    assert r.json()['server']['env'] == {'API_KEY': '***'}
    servers = client.get('/api/mcp/servers').json()['servers']
    row = next(s for s in servers if s['id'] == 'fake')
    assert row['state'] == 'running' and row['tools_count'] == 4 and row['secrets_keys'] == []
    # health-all
    h = client.get('/api/mcp/health').json()
    assert h['success'] is True and h['servers']['fake']['healthy'] is True
    # secrets: keys read-only, set write-only (значение не в ответе), delete
    assert client.get('/api/mcp/servers/fake/secrets').json()['keys'] == []
    r = client.post('/api/mcp/servers/fake/secrets', headers=GOOD_ORIGIN, json={'secrets': {'API_TOKEN': SECRET_VAL}})
    assert r.status_code == 200 and r.json()['keys'] == ['API_TOKEN'] and SECRET_VAL not in r.text
    assert client.get('/api/mcp/servers/fake/secrets').json()['keys'] == ['API_TOKEN']
    assert secrets.get('fake', 'API_TOKEN') == SECRET_VAL
    servers = client.get('/api/mcp/servers').json()['servers']
    assert SECRET_VAL not in json.dumps(servers)
    r = client.delete('/api/mcp/servers/fake/secrets/API_TOKEN', headers=GOOD_ORIGIN)
    assert r.json()['keys'] == []
    assert client.get('/api/mcp/servers/nope/secrets').status_code == 404
    # restart
    r = client.post('/api/mcp/servers/fake/restart', headers=GOOD_ORIGIN)
    assert r.json()['success'] is True and r.json()['state'] == 'running'
    # delete server
    r = client.delete('/api/mcp/servers/fake', headers=GOOD_ORIGIN)
    assert r.json()['success'] is True
    assert client.get('/api/mcp/servers').json()['servers'] == []
    assert client.delete('/api/mcp/servers/fake', headers=GOOD_ORIGIN).status_code == 404
    # audit покрывает новые mutating-роуты
    audit = client.get('/api/security/audit').json()
    paths = {x['path'] for x in audit['mutating_api']}
    assert '/api/mcp/servers' in paths and any(p.startswith('/api/mcp/servers/') for p in paths)
