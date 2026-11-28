# -*- coding: utf-8 -*-
"""MCP-01 (R-042): MCP client adapter — fake stdio MCP-server → capabilities 'mcp.<server>.<tool>' в Capability Gateway
(классификация read/write/critical, default critical), call строго через Gateway (READ auto, WRITE/CRITICAL →
confirmation single-use token), unregister при stop, метрики latency, PUT permissions persist + re-register."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_engine as AE  # noqa: E402
from core.mcp.client import McpClientManager, McpTransportError, load_servers, save_servers, servers_file  # noqa: E402
from mcp_fake_server import fake_stdio_cfg, write_fake_server  # noqa: E402


def _gw():
    return AE.CapabilityGateway(plugin_manager=lambda: None)


def _manager(tmp_path, gw=None):
    gw = gw or _gw()
    m = McpClientManager(data_dir=str(tmp_path), gateway=gw)
    path = write_fake_server(tmp_path)
    save_servers([fake_stdio_cfg(path)], servers_file(str(tmp_path)))
    return m, gw


def test_start_registers_tools_as_gateway_capabilities_with_classification(tmp_path):
    m, gw = _manager(tmp_path)
    try:
        r = m.start_server('fake')
        assert r['success'] is True and r['state'] == 'running' and r['tools_count'] == 4
        caps = {c['id']: c for c in gw.list_capabilities()}
        assert caps['mcp.fake.read_file']['level'] == 'read' and caps['mcp.fake.read_file']['policy'] == 'auto'
        assert caps['mcp.fake.write_file']['level'] == 'write' and caps['mcp.fake.write_file']['policy'] == 'confirm'
        assert caps['mcp.fake.delete_everything']['level'] == 'critical'
        assert caps['mcp.fake.frobnicate_zzz']['level'] == 'critical'
        assert caps['mcp.fake.read_file']['source'] == 'mcp:fake'
        tools = {t['capability']: t for t in m.list_tools()}
        assert tools['mcp.fake.read_file']['input_schema']['type'] == 'object'
    finally:
        m.stop_server('fake')


def test_read_tool_call_auto_through_gateway(tmp_path):
    m, gw = _manager(tmp_path)
    try:
        m.start_server('fake')
        r = m.call('fake', 'read_file', params={'path': 'README.md'})
        assert r['success'] is True and r['status'] == 'done'
        assert 'read_file' in json.dumps(r['result']['mcp_result'])
        metrics = m.metrics()
        assert metrics['mcp_tool_call_count'] >= 1
        assert metrics['mcp_tool_call_latency_p50'] is not None and metrics['target_p50_ms'] == 150
    finally:
        m.stop_server('fake')


def test_write_tool_requires_confirmation_single_use(tmp_path):
    m, gw = _manager(tmp_path)
    try:
        m.start_server('fake')
        r = m.call('fake', 'write_file', params={'path': 'x.txt'})
        assert r['success'] is True and r['status'] == 'confirmation_required'
        assert r['permission'] == 'write'
        cid = r['confirmation']['id']
        r2 = m.call('fake', 'write_file', params={'path': 'y.txt'}, confirmation_token=cid)
        assert r2['success'] is False and r2['code'] == 'confirmation_invalid'
        approved = gw.decide(cid, approve=True)
        assert approved['success'] is True and approved['status'] == 'done'
        r3 = m.call('fake', 'write_file', params={'path': 'x.txt'}, confirmation_token=cid)
        assert r3['success'] is False and r3['code'] == 'confirmation_invalid'
        crit = m.call('fake', 'delete_everything', params={})
        assert crit['status'] == 'confirmation_required' and crit['permission'] == 'critical'
    finally:
        m.stop_server('fake')


def test_stop_unregisters_capabilities(tmp_path):
    m, gw = _manager(tmp_path)
    m.start_server('fake')
    assert any(c['id'].startswith('mcp.fake.') for c in gw.list_capabilities())
    m.stop_server('fake')
    assert not any(c['id'].startswith('mcp.fake.') for c in gw.list_capabilities())
    assert m.list_servers()[0]['state'] == 'stopped'


def test_update_permissions_persists_and_reregisters(tmp_path):
    m, gw = _manager(tmp_path)
    try:
        m.start_server('fake')
        r = m.update_permissions('fake', {'write_file': 'read'})
        assert r['success'] is True
        saved = load_servers(servers_file(str(tmp_path)))
        cfg = next(c for c in saved['servers'] if c['id'] == 'fake')
        assert cfg['tool_permissions'] == {'write_file': 'read'}
        caps = {c['id']: c for c in gw.list_capabilities()}
        assert caps['mcp.fake.write_file']['level'] == 'read'
        r2 = m.call('fake', 'write_file', params={'path': 'z.txt'})
        assert r2['success'] is True and r2['status'] == 'done'
        bad = m.update_permissions('fake', {'write_file': 'bogus'})
        assert bad['success'] is False and bad['code'] == 'invalid_params'
        unknown = m.update_permissions('nope', {'a': 'read'})
        assert unknown['success'] is False and unknown['code'] == 'unknown_server'
    finally:
        m.stop_server('fake')


def test_invalid_config_and_unknown_server_do_not_crash(tmp_path):
    m = McpClientManager(data_dir=str(tmp_path), gateway=_gw())
    save_servers([
        {'id': 'bad', 'transport': 'sse', 'url': 'http://169.254.169.254/latest'},
        {'id': 'ok', 'transport': 'stdio', 'command': 'echo'},
    ], servers_file(str(tmp_path)))
    data = load_servers(servers_file(str(tmp_path)))
    assert 'bad' in data['errors']
    servers = m.list_servers()
    bad = next(s for s in servers if s['id'] == 'bad')
    assert bad['state'] == 'error' and 'link-local' in (bad['last_error'] or '')
    r = m.start_server('bad')
    assert r['success'] is False and r['state'] == 'error' and r['code'] == 'invalid_config'
    r = m.start_server('missing')
    assert r['success'] is False and r['code'] == 'unknown_server'
    with pytest.raises(McpTransportError):
        m._get_cfg('bad')


def test_health_and_redacted_listing(tmp_path):
    m, gw = _manager(tmp_path)
    try:
        m.start_server('fake')
        h = m.health_server('fake')
        assert h['success'] is True and h['healthy'] is True and isinstance(h['latency_ms'], int)
        srv = m.list_servers()[0]
        assert srv['config'].get('env') in (None, {}) or all(v == '***' for v in (srv['config'].get('env') or {}).values())
        assert 'command' in srv['config']
    finally:
        m.stop_server('fake')


def test_export_config_for_ide(tmp_path):
    m, _ = _manager(tmp_path)
    exp = m.export_config()
    assert exp['ide_config']['mcpServers']['drmAIcu']['args'] == ['-m', 'core.mcp.server']
    assert exp['transport'] == 'stdio'
