# -*- coding: utf-8 -*-
"""MCP-03 (R-044): transports — SSRF-gate loopback-only для URL, stdio handshake, malformed-ответы не роняют ядро,
SSE/streamable HTTP. Fake-сервер — tests/mcp_fake_server.py."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.mcp.transports import (  # noqa: E402
    HttpTransport,
    McpTransportError,
    StdioTransport,
    base_child_env,
    health,
    validate_mcp_url,
)
from mcp_fake_server import FakeHttpMcpServer, fake_stdio_cfg, write_fake_server  # noqa: E402


def test_validate_mcp_url_allows_loopback_only():
    assert validate_mcp_url('http://127.0.0.1:9000/sse')[0] is True
    assert validate_mcp_url('http://localhost:8080/mcp')[0] is True
    assert validate_mcp_url('http://[::1]:9000/mcp')[0] is True
    ok, why = validate_mcp_url('http://169.254.169.254/latest/meta-data')
    assert ok is False and 'link-local' in why
    assert validate_mcp_url('http://10.0.0.5:9000/mcp')[0] is False
    assert validate_mcp_url('http://8.8.8.8:9000/mcp')[0] is False
    assert validate_mcp_url('http://user:pass@127.0.0.1:9000/mcp')[0] is False
    assert validate_mcp_url('ftp://127.0.0.1:21')[0] is False
    assert validate_mcp_url('')[0] is False
    assert validate_mcp_url('not a url')[0] is False


def test_base_child_env_is_allowlist_only():
    env = base_child_env({'PATH': '/usr/bin', 'SECRET_TOKEN': 'abc123', 'HOME': '/home/x', 'WEIRD': '1'})
    assert env.get('PATH') == '/usr/bin'
    assert 'SECRET_TOKEN' not in env and 'WEIRD' not in env


def test_stdio_transport_handshake_tools_call_and_close(tmp_path):
    server_path = write_fake_server(tmp_path)
    t = StdioTransport(sys.executable, [server_path], env=base_child_env())
    t.start()
    try:
        init = t.request('initialize', {'protocolVersion': '2024-11-05', 'capabilities': {}, 'clientInfo': {'name': 'test', 'version': '0'}})
        assert init['serverInfo']['name'] == 'fake-mcp'
        t.notify('notifications/initialized')
        tools = t.request('tools/list', {})
        names = [x['name'] for x in tools['tools']]
        assert names == ['read_file', 'write_file', 'delete_everything', 'frobnicate_zzz']
        r = t.request('tools/call', {'name': 'read_file', 'arguments': {'path': 'README.md'}})
        assert 'read_file' in r['content'][0]['text']
        assert health(t)['ok'] is True
        with pytest.raises(McpTransportError) as ei:
            t.request('no/such/method', timeout=3)
        assert ei.value.code == 'rpc_error'
    finally:
        t.close()
    assert t.proc is None


def test_stdio_malformed_response_raises_but_core_survives(tmp_path):
    server_path = write_fake_server(tmp_path)
    t = StdioTransport(sys.executable, [server_path], env=base_child_env(), timeout=3)
    t.start()
    try:
        with pytest.raises(McpTransportError) as ei:
            t.request('tools/call', {'name': 'explode', 'arguments': {}}, timeout=2)
        assert ei.value.code in ('timeout', 'malformed_response', 'transport_closed')
        assert t.malformed_count >= 1
        assert t.request('ping', timeout=3) == {}
    finally:
        t.close()


def test_stdio_launch_failure_is_transport_error():
    t = StdioTransport('definitely-not-a-real-command-xyz', env=base_child_env())
    with pytest.raises(McpTransportError) as ei:
        t.start()
    assert ei.value.code == 'launch_failed'


def test_http_transport_rejects_non_loopback_before_network():
    with pytest.raises(McpTransportError) as ei:
        HttpTransport('http://169.254.169.254/latest', kind='streamable')
    assert ei.value.code == 'url_rejected'
    with pytest.raises(McpTransportError):
        HttpTransport('https://192.0.2.1/mcp', kind='sse')


def test_http_transport_streamable_json_and_sse():
    with FakeHttpMcpServer() as srv:
        t = HttpTransport(srv.url, kind='streamable', timeout=5)
        t.start()
        try:
            assert t.request('ping') == {}
            r = t.request('tools/call', {'name': 'x', 'arguments': {}})
            assert r['ok'] is True
            with pytest.raises(McpTransportError) as ei:
                t.request('tools/call', {'name': 'explode', 'arguments': {}}, timeout=5)
            assert ei.value.code == 'malformed_response'
            assert t.malformed_count >= 1
            assert t.request('ping') == {}
        finally:
            t.close()


def test_http_transport_sse_response_parsed():
    with FakeHttpMcpServer() as srv:
        import requests
        t = HttpTransport(srv.url, kind='sse', timeout=5)
        t.start()
        try:
            r = requests.post(srv.url, json={'jsonrpc': '2.0', 'id': 1, 'method': 'ping'},
                              headers={'Accept': 'text/event-stream'}, timeout=5)
            assert r.headers['content-type'].startswith('text/event-stream')
            msg = t._parse_sse(r.text, 1)
            assert msg['result'] == {}
            assert t._parse_sse(r.text, 999) is None
        finally:
            t.close()


def test_make_transport_factory(tmp_path):
    from core.mcp.transports import make_transport
    server_path = write_fake_server(tmp_path)
    cfg = fake_stdio_cfg(server_path)
    cfg['_resolved_env'] = base_child_env()
    t = make_transport(cfg)
    assert t.kind == 'stdio'
    with pytest.raises(McpTransportError):
        make_transport({'transport': 'sse', 'url': 'http://169.254.169.254/x'})
