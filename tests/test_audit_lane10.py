# -*- coding: utf-8 -*-
"""lane10 AUDIT (§8.1 Фаза 0, issue #125): тесты-инварианты R-066/R-067/R-068.

Через core.audit проверяем фактическую инвентаризацию провайдеров из кода
(R-066), контракты Capability Gateway / plugin-системы (R-067) и MCP-мост
tool -> capability -> READ/WRITE/CRITICAL (R-068). Без сетевых вызовов и
мутаций: только чтение модулей/каталогов/доков + in-memory/tmp_state.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import audit

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

EXPECTED_PROVIDERS = {'ollama', 'bionic', 'lmstudio', 'strata', 'llamacpp',
                      'groq', 'openrouter', 'together', 'huggingface', 'gemini'}  # lane32 R-073


# ---------------------------------------------------------- пакет и отчёты

def test_audit_package_surface():
    assert audit.AUDIT_LANE == 'lane10'
    assert audit.AUDIT_ISSUE == 125
    assert audit.AUDIT_R_IDS == ('R-066', 'R-067', 'R-068')
    assert set(audit.AUDIT_REPORTS) == set(audit.AUDIT_R_IDS)
    for rid, rel in audit.AUDIT_REPORTS.items():
        assert rel == 'docs/AUDIT_%s.md' % {'R-066': 'PROVIDERS', 'R-067': 'GATEWAY', 'R-068': 'MCP'}[rid]
        assert os.path.isfile(os.path.join(BASE, rel)), rel


def test_reports_contain_rids_and_no_secrets():
    result = audit.audit_reports()
    for rid, errors in result.items():
        assert errors == [], '%s: %s' % (rid, errors)


def test_reports_are_not_empty():
    for rid in audit.AUDIT_R_IDS:
        text = audit.read_report(rid)
        assert len(text.splitlines()) >= 40, rid
        assert audit.scan_for_secrets(text) == [], rid


# ---------------------------------------------------------- R-066 providers

def test_provider_protocol_meta_invariants():
    import agent_engine
    meta = audit.provider_protocol_meta()
    assert set(meta.keys()) == EXPECTED_PROVIDERS
    for pid, m in meta.items():
        assert audit.validate_provider_meta(pid, m) == [], pid
    for pid in audit.LOCAL_PROVIDERS:
        assert meta[pid]['kind'] == 'local'
        assert float(meta[pid]['timeout_sec']) == 120.0
    for pid in audit.CLOUD_PROVIDERS:
        assert meta[pid]['kind'] == 'cloud'
        assert float(meta[pid]['timeout_sec']) == 60.0
    assert audit.provider_protocol_meta() == agent_engine.PROVIDER_PROTOCOL_META


def test_provider_inventory_matches_router_and_catalog():
    inventory = {row['id']: row for row in audit.provider_inventory()}
    assert set(inventory) == EXPECTED_PROVIDERS
    for row in inventory.values():
        assert row['errors'] == [], row['id']
    sets = audit.router_provider_sets()
    assert sets['local'] == set(audit.LOCAL_PROVIDERS)
    assert sets['cloud'] == set(audit.CLOUD_PROVIDERS)
    catalog = audit.catalog_providers()
    assert set(catalog.keys()) == EXPECTED_PROVIDERS
    for pid, pinfo in catalog.items():
        tier = pinfo.get('tier')
        expected = 'local' if pid in audit.LOCAL_PROVIDERS else 'cloud'
        assert tier == expected, pid


def test_quota_limits_cover_exactly_cloud_providers():
    limits = audit.quota_limits()
    assert set(limits.keys()) == set(audit.CLOUD_PROVIDERS)
    assert limits['groq'] == {'tokens_hour': 30000, 'req_day': 14400, 'free': True}
    assert limits['together'].get('free') is False


def test_trigger_classification_is_429_only():
    assert audit.classify_trigger(status_code=429) == 'quota_429'
    assert audit.classify_trigger(status_code=401) is None
    assert audit.classify_trigger(status_code=500) is None
    assert audit.classify_trigger(status_code=200) is None
    assert audit.classify_trigger(kind='timeout') is None
    assert audit.classify_trigger(kind='abort') is None
    assert audit.classify_trigger(kind='context_overflow') is None
    assert audit.switch_triggers() == {'quota_429'}


def test_failover_defaults():
    cfg = audit.failover_defaults()
    assert cfg['cooldown_sec'] == 60
    assert cfg['max_hops'] == 3
    assert cfg['cloud_free_enabled'] is True
    assert cfg['paid_opt_in'] is False


# ---------------------------------------------------------- R-067 gateway

def test_engine_gateway_constants_match_audit():
    import agent_engine
    assert agent_engine.GATEWAY_POLICY_BY_LEVEL == audit.POLICY_BY_LEVEL
    assert agent_engine.CAPABILITY_ID_RE.pattern == audit.CAPABILITY_ID_RE.pattern
    assert agent_engine.GATEWAY_TTL_SECONDS == audit.CONFIRMATION_TTL_SECONDS == 900


def test_builtin_capabilities_are_read_auto():
    import agent_engine
    ids = audit.builtin_capability_ids()
    assert ids == ['agent.context.read', 'models.list', 'providers.status']
    gw = agent_engine.CapabilityGateway(engine=None)
    rows = gw.list_capabilities()
    builtin = [r for r in rows if r['source'] == 'agent']
    assert len(builtin) == 3
    for row in builtin:
        assert row['level'] == 'read'
        assert row['policy'] == 'auto'
        assert audit.validate_capability_row(row) == []


def test_gateway_execute_guards():
    import agent_engine
    gw = agent_engine.CapabilityGateway(engine=None)
    r = gw.execute('no-dot-id')
    assert r['success'] is False and r['code'] == 'invalid_capability_id'
    r = gw.execute('unknown.thing')
    assert r['success'] is False and r['code'] == 'unknown_capability'
    r = gw.execute('providers.status', {'providers': []}, confirmation_token='tok')
    assert r['success'] is False and r['code'] == 'unexpected_confirmation'
    r = gw.execute('providers.status', {'providers': []})
    assert r['success'] is True and r['status'] == 'done' and r['result'] == {'statuses': {}}
    r = gw.execute('models.list', {})
    assert r['success'] is False and r['code'] == 'invalid_params'


def test_permission_levels_read_write_critical():
    assert audit.permission_level('demo.storage.read') == 'read'
    assert audit.permission_level('repos.write') == 'write'
    assert audit.permission_level('repos.sync') == 'write'
    assert audit.permission_level('demo.storage.merge') == 'critical'
    assert audit.permission_level('demo.storage.delete') == 'critical'
    assert audit.permission_level('repos.remote.delete') == 'critical'
    assert audit.permission_level('sandbox.net.example.com') == 'write'
    assert audit.permission_level('sandbox.fs./tmp/x') == 'write'
    with pytest.raises(ValueError):
        audit.permission_level('demo.storage.unknown')


def test_minimum_policy_and_auto_allowlist():
    assert audit.minimum_policy('demo', 'demo.storage.read') == 'auto'
    assert audit.minimum_policy('demo', 'demo.storage.write') == 'confirm'
    assert audit.minimum_policy('demo', 'demo.storage.merge') == 'critical'
    assert audit.auto_confirmed_capabilities() == {('repos', 'repos.sync')}
    assert audit.minimum_policy('repos', 'repos.sync') == 'auto'


def test_confirmation_manager_single_use_token(tmp_path):
    from core.plugins.confirmations import ConfirmationError, ConfirmationManager
    now = [1000.0]
    cm = ConfirmationManager(path=str(tmp_path / 'confirmations.json'), ttl=900, now=lambda: now[0])
    item = cm.create('repos', 'repos.push', {'path': '/x'}, 'repos.write', 'confirm')
    assert audit.validate_confirmation_item(item) == []
    out = cm.consume(item['id'], plugin_id='repos', capability='repos.push',
                       permission='repos.write', policy='confirm', params={'path': '/x'})
    assert out['id'] == item['id']
    with pytest.raises(ConfirmationError):
        cm.consume(item['id'], plugin_id='repos', capability='repos.push',
                   permission='repos.write', policy='confirm', params={'path': '/x'})
    item2 = cm.create('repos', 'repos.push', {'path': '/x'}, 'repos.write', 'confirm')
    with pytest.raises(ConfirmationError):
        cm.consume(item2['id'], plugin_id='repos', capability='repos.push',
                   permission='repos.write', policy='confirm', params={'path': '/y'})
    item3 = cm.create('repos', 'repos.push', {'path': '/x'}, 'repos.write', 'confirm')
    now[0] += 901
    with pytest.raises(ConfirmationError):
        cm.consume(item3['id'], plugin_id='repos', capability='repos.push',
                   permission='repos.write', policy='confirm', params={'path': '/x'})


def test_repos_manifest_contract():
    from core.plugins.models import REQUIRED_FIELDS, validate_manifest
    with open(os.path.join(BASE, 'plugins', 'repos', 'plugin.json'), 'r', encoding='utf-8') as f:
        manifest = json.load(f)
    for field in REQUIRED_FIELDS:
        assert field in manifest
    _m, errors = validate_manifest(manifest)
    assert errors == []
    assert manifest['permissions'] == ['repos.read', 'repos.write', 'repos.sync']
    for p in manifest['permissions']:
        assert audit.permission_level(p) in audit.LEVELS


# ---------------------------------------------------------- R-068 MCP

def test_mcp_tool_classification_read_write_critical():
    from core.mcp import auth
    assert auth.classify_tool('read_file') == 'read'
    assert auth.classify_tool('list_dir') == 'read'
    assert auth.classify_tool('write_file') == 'write'
    assert auth.classify_tool('run_command') == 'write'
    assert auth.classify_tool('delete_file') == 'critical'
    assert auth.classify_tool('totally_unknown_verb') == 'critical'
    assert auth.classify_tool('write_file', overrides={'write_file': 'read'}) == 'read'
    assert auth.tool_permission('fs', 'read_file') == ('mcp.fs.read', 'read')
    assert auth.tool_permission('fs', 'write_file') == ('mcp.fs.write', 'write')
    assert auth.tool_permission('fs', 'delete_file') == ('mcp.fs.delete', 'critical')


def test_mcp_tool_capability_row_matches_gateway_policy():
    for tool, level in (('read_file', 'read'), ('write_file', 'write'), ('delete_file', 'critical')):
        row = audit.mcp_tool_capability('fs', tool)
        assert row['level'] == level
        assert row['policy'] == audit.POLICY_BY_LEVEL[level]
        assert row['capability'].startswith('mcp.fs.')
        assert audit.validate_capability_row(row) == []
        assert audit.permission_level(row['permission']) == level


def test_mcp_server_cfg_validation():
    assert 'command' in ' '.join(audit.validate_mcp_server_cfg({'id': 'fs', 'transport': 'stdio'}))
    assert audit.validate_mcp_server_cfg({'id': 'fs', 'transport': 'stdio', 'command': 'npx'}) == []
    assert audit.validate_mcp_server_cfg({'id': 'BAD', 'transport': 'stdio', 'command': 'x'})
    assert audit.validate_mcp_server_cfg({'id': 'x', 'transport': 'sse'})  # no url
    assert audit.validate_mcp_server_cfg({'id': 'x', 'transport': 'streamable', 'url': 'http://127.0.0.1:9000/mcp'}) == []
    errors = audit.validate_mcp_server_cfg({'id': 'x', 'transport': 'streamable', 'url': 'http://8.8.8.8:9000/mcp'})
    assert any('url' in e for e in errors)
    errors = audit.validate_mcp_server_cfg({'id': 'x', 'transport': 'stdio', 'command': 'x', 'env': ['nope']})
    assert any('env' in e for e in errors)
    errors = audit.validate_mcp_server_cfg({'id': 'x', 'transport': 'stdio', 'command': 'x',
                                             'tool_permissions': {'a': 'nope'}})
    assert any('tool_permissions' in e for e in errors)


def test_mcp_url_loopback_only():
    ok, _why = audit.validate_mcp_url('http://127.0.0.1:9000/mcp')
    assert ok
    ok, _why = audit.validate_mcp_url('http://[::1]:9000/mcp')
    assert ok
    ok, why = audit.validate_mcp_url('http://8.8.8.8:9000/mcp')
    assert not ok and 'loopback' in why
    ok, _why = audit.validate_mcp_url('http://169.254.169.254/latest/meta-data')
    assert not ok
    ok, _why = audit.validate_mcp_url('http://user:pass@127.0.0.1:9000/mcp')
    assert not ok
    ok, _why = audit.validate_mcp_url('file:///etc/passwd')
    assert not ok


def test_mcp_env_sanitize_and_redaction():
    from core.mcp.auth import redacted_server_cfg, sanitize_env
    token = 't' * 16
    os_env = {'MY_TOKEN': token, 'PATH': '/usr/bin', 'SECRET_OTHER': 's' * 16}
    env_cfg = {'A': {'secret': 'MY_TOKEN'}, 'B': '${MY_TOKEN}', 'C': 'literal', '1BAD': 'x'}
    out, resolved = sanitize_env(env_cfg, os_env=os_env)
    assert out['A'] == token and out['B'] == token
    assert out['C'] == 'literal'
    assert '1BAD' not in out
    assert out['PATH'] == '/usr/bin'
    assert 'SECRET_OTHER' not in out
    assert sorted(resolved) == ['A', 'B']
    safe = redacted_server_cfg({'env': {'A': token}, 'url': 'http://u:p@127.0.0.1:9000/mcp', '_resolved_env': {'A': token}})
    assert safe['env'] == {'A': '***'}
    assert 'u:p' not in safe['url'] and '127.0.0.1:9000' in safe['url']
    assert '_resolved_env' not in safe


def test_mcp_server_export_is_read_only():
    from core.mcp.server import McpServerCore

    class FakeGw:
        def list_capabilities(self):
            return [
                {'id': 'agent.context.read', 'permission': 'agent.read', 'schema': {'type': 'object'}, 'description': 'read ctx'},
                {'id': 'repos.sync', 'permission': 'repos.sync', 'schema': None, 'description': 'write sync'},
            ]

        def execute(self, cid, params=None, confirmation_token=None):
            return {'success': True, 'status': 'done', 'result': {'echo': params}}

    core = McpServerCore(gateway=lambda: FakeGw())
    r = core.handle_payload(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}))
    tools = r['result']['tools']
    assert [t['name'] for t in tools] == ['agent_context_read']
    r = core.handle_payload(json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                                        'params': {'name': 'repos_sync', 'arguments': {}}}))
    assert r['error']['code'] == -32602
    r = core.handle_payload(json.dumps({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                                        'params': {'name': 'agent_context_read', 'arguments': {'a': 1}}}))
    assert r['result']['isError'] is False
    assert 'error' not in r
    r = core.handle_payload('not json at all')
    assert r['error']['code'] == -32700
    r = core.handle_payload(json.dumps({'jsonrpc': '2.0', 'id': 4, 'method': 'no/such'}))
    assert r['error']['code'] == -32601
    assert core.handle_payload(json.dumps({'jsonrpc': '2.0', 'method': 'notifications/initialized'})) is None


def test_mcp_identity_is_secretless():
    from core.mcp import auth
    ident = auth.identity()
    assert ident['principal'] == 'drmAIcu-local'
    assert ident['scopes'] == ['mcp.read', 'mcp.write', 'mcp.critical']
    assert audit.scan_for_secrets(json.dumps(ident)) == []
