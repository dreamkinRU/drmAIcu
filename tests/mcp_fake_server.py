# -*- coding: utf-8 -*-
"""Helper для tests/test_mcp_*.py: fake MCP-server (stdio, newline-delimited JSON-RPC) и mini HTTP MCP endpoint.

Не собирается pytest (не test_*.py)."""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FAKE_SERVER_SOURCE = r'''
import json, os, sys
def send(o):
    sys.stdout.write(json.dumps(o) + "\n")
    sys.stdout.flush()
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        msg = json.loads(line)
    except Exception:
        send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
        continue
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake-mcp", "version": "0.1"}}})
    elif method == "tools/list":
        send({"jsonrpc": "2.0", "id": mid, "result": {"tools": [
            {"name": "read_file", "description": "read a file", "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}}},
            {"name": "write_file", "description": "write a file", "inputSchema": {"type": "object"}},
            {"name": "delete_everything", "description": "danger", "inputSchema": {"type": "object"}},
            {"name": "frobnicate_zzz", "description": "unknown verb", "inputSchema": {"type": "object"}}
        ]}})
    elif method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name")
        if name == "explode":
            sys.stdout.write("this is not json\n")
            sys.stdout.flush()
            continue
        send({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": json.dumps({"echo": name, "arguments": params.get("arguments") or {}, "env_api_key": os.environ.get("API_KEY")})}]}})
    elif method == "ping":
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
    elif mid is not None:
        send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "unknown method"}})
'''


def write_fake_server(tmp_path):
    path = os.path.join(str(tmp_path), 'fake_mcp_server.py')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(FAKE_SERVER_SOURCE)
    return path


def fake_stdio_cfg(server_path, sid='fake', **extra):
    cfg = {
        'id': sid,
        'name': 'fake mcp',
        'transport': 'stdio',
        'command': sys.executable,
        'args': [server_path],
        'enabled': True,
        'timeout_sec': 10,
    }
    cfg.update(extra)
    return cfg


class _McpHttpHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(length) if length else b''
        try:
            msg = json.loads(raw.decode('utf-8'))
        except ValueError:
            body = json.dumps({'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'parse error'}}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        mid = msg.get('id')
        method = msg.get('method')
        if method == 'ping':
            result = {'jsonrpc': '2.0', 'id': mid, 'result': {}}
        elif method == 'initialize':
            result = {'jsonrpc': '2.0', 'id': mid, 'result': {'protocolVersion': '2024-11-05', 'capabilities': {}, 'serverInfo': {'name': 'fake-http', 'version': '0.1'}}}
        elif method == 'tools/call' and (msg.get('params') or {}).get('name') == 'explode':
            body = b'this is not json'
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        else:
            result = {'jsonrpc': '2.0', 'id': mid, 'result': {'ok': True, 'method': method, 'authorization': self.headers.get('Authorization')}}
        if 'text/event-stream' in (self.headers.get('Accept') or '') and 'application/json' not in (self.headers.get('Accept') or ''):
            body = ('event: message\ndata: ' + json.dumps(result) + '\n\n').encode()
            ctype = 'text/event-stream'
        else:
            body = json.dumps(result).encode()
            ctype = 'application/json'
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class FakeHttpMcpServer:
    """loopback HTTP MCP endpoint (streamable JSON или SSE по Accept) на ThreadingHTTPServer."""

    def __init__(self):
        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), _McpHttpHandler)
        self.port = self.httpd.server_address[1]
        self.url = 'http://127.0.0.1:%d/mcp' % self.port
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        return False
