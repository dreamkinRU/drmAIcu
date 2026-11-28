# -*- coding: utf-8 -*-
"""MCP-02 (R-043): drmAIcu как MCP-server — экспорт ТОЛЬКО READ capabilities как tools; JSON-RPC dispatch
(initialize/ping/tools/list/tools/call), batch, notifications; malformed → ошибки -32700/-32600/-32601/-32602, never raise."""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_engine as AE  # noqa: E402
from core.mcp.server import McpServerCore, sanitize_tool_name  # noqa: E402


def _gw():
    gw = AE.CapabilityGateway(plugin_manager=lambda: None)
    gw.register(AE.AgentCapability('agent.test.write', 'agent.test.write', lambda p: {'ok': True},
                                  schema={'type': 'object'}, description='write test'))
    return gw


def test_sanitize_tool_name():
    assert sanitize_tool_name('agent.context.read') == 'agent_context_read'
    assert sanitize_tool_name('weird name!!') == 'weird_name'
    assert len(sanitize_tool_name('a' * 100)) <= 64


def test_initialize_ping_and_read_only_tools_list():
    core = McpServerCore(gateway=_gw())
    r = core.handle_message({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize'})
    assert r['result']['serverInfo']['name'] == 'drmAIcu'
    assert 'tools' in r['result']['capabilities']
    assert core.handle_message({'jsonrpc': '2.0', 'id': 2, 'method': 'ping'})['result'] == {}
    tools = core.handle_message({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/list'})['result']['tools']
    names = [t['name'] for t in tools]
    assert 'agent_context_read' in names
    assert 'agent_test_write' not in names
    assert all(t['inputSchema'].get('type') == 'object' for t in tools)


def test_tools_call_read_executes_via_gateway_write_not_exported():
    gw = _gw()
    core = McpServerCore(gateway=gw)
    r = core.handle_message({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                             'params': {'name': 'agent_context_read', 'arguments': {'files': ['README.md']}}})
    assert r['result']['isError'] is False
    assert '"success": true' in r['result']['content'][0]['text']
    r2 = core.handle_message({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                              'params': {'name': 'agent_test_write', 'arguments': {}}})
    assert r2['error']['code'] == -32602
    assert 'read-only' in r2['error']['message']


def test_malformed_and_unknown_messages_never_raise():
    core = McpServerCore(gateway=_gw())
    assert core.handle_payload('{not json')['error']['code'] == -32700
    assert core.handle_payload('[]')['error']['code'] == -32600
    assert core.handle_message([1, 2])['error']['code'] == -32600
    assert core.handle_message({'jsonrpc': '1.0', 'id': 1, 'method': 'ping'})['error']['code'] == -32600
    assert core.handle_message({'jsonrpc': '2.0', 'id': 9, 'method': 'no/such'})['error']['code'] == -32601
    assert core.handle_message({'jsonrpc': '2.0', 'method': 'notifications/initialized'}) is None
    batch = core.handle_payload(json.dumps([
        {'jsonrpc': '2.0', 'id': 1, 'method': 'ping'},
        {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
        {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
    ]))
    assert isinstance(batch, list) and len(batch) == 2
    assert core.handle_payload(b'{"jsonrpc":"2.0","id":5,"method":"ping"}')['result'] == {}


def test_stdio_main_loop_subprocess():
    code = (
        "import sys; sys.path.insert(0, %r);"
        "from core.mcp.server import run_stdio;"
        "run_stdio(gateway=lambda: None)" % os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )
    proc = subprocess.Popen([sys.executable, '-c', code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            text=True, encoding='utf-8')
    try:
        proc.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize'}) + '\n')
        proc.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}) + '\n')
        proc.stdin.write('garbage\n')
        proc.stdin.flush()
        line1 = json.loads(proc.stdout.readline())
        line2 = json.loads(proc.stdout.readline())
        line3 = json.loads(proc.stdout.readline())
        assert line1['result']['serverInfo']['name'] == 'drmAIcu'
        assert line2['result']['tools'] == []
        assert line3['error']['code'] == -32700
    finally:
        proc.terminate()
        proc.wait(timeout=5)
