# -*- coding: utf-8 -*-
"""MCP-04 (R-045): auth & permission bridging — classify_tool (default critical), tool_permission ↔ permission_level,
sanitize_env (изоляция секретов), redacted_server_cfg (redaction), bridge_rows (sync), identity без секретов."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.mcp import auth  # noqa: E402
from core.plugins.permissions import permission_level  # noqa: E402


def test_classify_tool_verbs_and_default_critical():
    assert auth.classify_tool('read_file') == 'read'
    assert auth.classify_tool('list_dir') == 'read'
    assert auth.classify_tool('search_docs') == 'read'
    assert auth.classify_tool('write_file') == 'write'
    assert auth.classify_tool('run_shell') == 'write'
    assert auth.classify_tool('delete_everything') == 'critical'
    assert auth.classify_tool('git_merge') == 'critical'
    assert auth.classify_tool('frobnicate_zzz') == 'critical'
    assert auth.classify_tool('') == 'critical'
    assert auth.classify_tool('Write_File') == 'write'


def test_classify_tool_overrides_win():
    assert auth.classify_tool('read_file', {'read_file': 'critical'}) == 'critical'
    assert auth.classify_tool('custom', {'custom': 'read'}) == 'read'
    assert auth.classify_tool('custom', {'custom': 'bogus'}) == 'critical'


def test_tool_permission_compatible_with_gateway_permission_level():
    for tool, expected in (('read_file', 'read'), ('write_file', 'write'), ('delete_x', 'critical')):
        permission, cls = auth.tool_permission('fs', tool)
        assert cls == expected
        assert permission.startswith('mcp.fs.')
        assert permission_level(permission) == expected


def test_sanitize_env_resolves_secrets_and_skips_bad_keys():
    os_env = {'PATH': '/usr/bin', 'MCP_FS_TOKEN': 'super-secret-value', 'HOME': '/h'}
    env_cfg = {
        'API_TOKEN': {'secret': 'MCP_FS_TOKEN'},
        'OTHER': '${MCP_FS_TOKEN}',
        'MISSING': {'secret': 'NOT_SET_XYZ'},
        'LITERAL': 'plain',
        'bad key!': 'x',
        'NUM': 5,
    }
    env, resolved = auth.sanitize_env(env_cfg, os_env=os_env)
    assert env['API_TOKEN'] == 'super-secret-value'
    assert env['OTHER'] == 'super-secret-value'
    assert 'MISSING' not in env
    assert env['LITERAL'] == 'plain'
    assert 'bad key!' not in env and 'NUM' not in env
    assert env['PATH'] == '/usr/bin'
    assert set(resolved) == {'API_TOKEN', 'OTHER'}
    dumped = str(env)
    assert 'super-secret-value' in dumped


def test_redacted_server_cfg_masks_secrets_and_userinfo():
    cfg = {
        'id': 'fs', 'transport': 'stdio', 'command': 'npx',
        'env': {'API_TOKEN': {'secret': 'MCP_FS_TOKEN'}},
        'url': 'http://user:pass@127.0.0.1:9000/mcp',
        '_resolved_env': {'API_TOKEN': 'super-secret-value'},
    }
    safe = auth.redacted_server_cfg(cfg)
    assert safe['env'] == {'API_TOKEN': '***'}
    assert '_resolved_env' not in safe
    assert 'user:pass' not in safe.get('url', '')
    assert 'super-secret-value' not in str(safe)


def test_bridge_rows_synced_and_levels():
    tools = [
        {'server': 'fs', 'tool': 'read_file', 'capability': 'mcp.fs.read_file'},
        {'server': 'fs', 'tool': 'write_file', 'capability': 'mcp.fs.write_file'},
        {'server': 'fs', 'tool': 'delete_all', 'capability': 'mcp.fs.delete_all'},
    ]
    rows = auth.bridge_rows(tools)
    assert [r['cls'] for r in rows] == ['read', 'write', 'critical']
    assert [r['level'] for r in rows] == ['read', 'write', 'critical']
    assert [r['policy'] for r in rows] == ['auto', 'confirm', 'critical']
    assert all(r['synced'] for r in rows)


def test_identity_has_no_secrets_and_threat_model_documented():
    ident = auth.identity()
    assert ident['principal'] == 'drmAIcu-local'
    assert 'secret' not in str(ident).lower() or 'секрет' in str(ident).lower()
    tm = auth.THREAT_MODEL
    assert set(tm.keys()) == {'auth_bridging', 'permission_sync', 'malicious_mcp_server'}
    assert 'SANDBOX-01/02' in tm['malicious_mcp_server']['mitigation']
