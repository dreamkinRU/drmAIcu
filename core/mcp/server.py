# -*- coding: utf-8 -*-
"""core.mcp.server — MCP-02 (R-043): drmAIcu сам становится MCP-server для внешних IDE (Cursor, Claude Desktop, Cline).

Запуск: `python -m core.mcp.server` (stdio, newline-delimited JSON-RPC) или HTTP: POST /api/mcp/rpc (streamable),
GET /api/mcp/sse (SSE endpoint-event). Только READ capabilities Gateway экспортируются как tools на первом этапе;
мутирующие операции — отдельное ручное подтверждение (confirmation) в Gateway, наружу не отдаются.
Malformed-сообщения → JSON-RPC ошибки, ядро не падает.
Lane15 MCP-SERVER (§8.3: R-079, issue #135): поверх Gateway READ capabilities экспортируются свои READ tools
`drmai_*` (диагностика, состояние обновлений, repos READ) — см. core/mcp/capability_export.py; каждый tool обязан
иметь класс read (fail closed), ответы и аудит логируются с redaction (SEC-02/OBS-01).
"""
import json
import re
import sys

from core.plugins.permissions import permission_level
from . import auth
from . import capability_export
from .transports import MCP_PROTOCOL_VERSION

TOOL_NAME_RE = re.compile(r'^[a-zA-Z0-9_-]{1,64}$')


def _version():
    try:
        from version import VERSION
        return VERSION
    except Exception:
        return '0.0.0'


def sanitize_tool_name(cap_id):
    """capability id → валидное MCP tool name ([a-zA-Z0-9_-]{1,64})."""
    nm = re.sub(r'[^a-zA-Z0-9_-]+', '_', str(cap_id)).strip('_')
    return nm[:64] or 'cap'


def _gw(gateway):
    if gateway is not None:
        return gateway() if callable(gateway) else gateway
    try:
        from api.shared import get_engine
        e = get_engine()
        return getattr(e, 'gateway', None) if e is not None else None
    except Exception:
        return None


class McpServerCore:
    """JSON-RPC 2.0 dispatch MCP server export. READ-only tools: Gateway READ capabilities + свои drmai_* tools (R-079)."""

    def __init__(self, gateway=None, manager=None, stdio_mode=False, export_own=False):
        self._gateway = gateway
        self._manager = manager
        self._stdio_mode = stdio_mode
        # R-079: свои READ tools drmai_* (capability_export) поверх Gateway READ — включается всеми
        # реальными entry points (run_stdio, /api/mcp/rpc, /api/mcp/server/*); дефолт False сохраняет контракт MCP-02.
        self._export_own = export_own

    def _audit_tool_call(self, name, capability, ok):
        """SEC-02/OBS-01: аудит экспортированного tools/call — log + obs emit, redaction, без значений параметров.

        В stdio-режиме stdout — JSON-RPC канал, поэтому аудит уходит в stderr (никогда не в stdout)."""
        line = capability_export.redact('MCP server tools/call %s (capability %s, class read) success=%s' % (name, capability, ok))
        if self._stdio_mode:
            try:
                sys.stderr.write('[AUDIT] ' + line + '\n')
            except Exception:
                pass
        else:
            try:
                from api.shared import log
                log(line, 'AUDIT')
            except Exception:
                pass
        try:
            from core import obs
            obs.emit('mcp.server.tool_call', line, level='info',
                     tool=str(name), capability=str(capability), cls='read', success=bool(ok))
        except Exception:
            pass

    def _read_tools(self):
        gw = _gw(self._gateway)
        if gw is None:
            return []
        tools = []
        try:
            caps = gw.list_capabilities()
        except Exception:
            caps = []
        seen = set()
        for c in caps:
            try:
                level = permission_level(c.get('permission') or '')
            except ValueError:
                continue
            if level != 'read':
                continue
            name = sanitize_tool_name(c.get('id') or '')
            if name in seen:
                continue
            seen.add(name)
            tools.append({
                'name': name,
                'description': '%s [%s] — %s' % (c.get('id'), c.get('permission'), str(c.get('description') or '')[:200]),
                'inputSchema': c.get('schema') or {'type': 'object'},
                '_capability': c.get('id'),
                '_permission': c.get('permission'),
                '_cls': 'read',
                '_source': str(c.get('source') or 'gateway'),
            })
        # Lane15 R-079: свои READ tools (drmai_*: диагностика/обновления/repos READ) — только класс read, fail closed
        if self._export_own:
            for rec in capability_export.exported_tools(gateway=gw, manager=self._manager):
                if rec['name'] in seen:
                    continue
                seen.add(rec['name'])
                tools.append({
                    'name': rec['name'],
                    'description': rec['description'],
                    'inputSchema': rec.get('inputSchema') or {'type': 'object'},
                    '_capability': rec['capability'],
                    '_permission': rec['permission'],
                    '_cls': rec['cls'],
                    '_source': str(rec.get('source') or 'drmai'),
                })
        return tools

    def handle_message(self, msg):
        """→ response dict | None (для notifications). Никогда не бросает исключений."""
        try:
            if not isinstance(msg, dict):
                return {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32600, 'message': 'invalid request: not an object'}}
            mid = msg.get('id')
            method = msg.get('method')
            if msg.get('jsonrpc') != '2.0' or not isinstance(method, str):
                return {'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32600, 'message': 'invalid request: jsonrpc/method'}}
            if method.startswith('notifications/'):
                return None
            if method == 'initialize':
                return {'jsonrpc': '2.0', 'id': mid, 'result': {
                    'protocolVersion': MCP_PROTOCOL_VERSION,
                    'capabilities': {'tools': {'listChanged': False}},
                    'serverInfo': {'name': 'drmAIcu', 'version': _version()},
                }}
            if method == 'ping':
                return {'jsonrpc': '2.0', 'id': mid, 'result': {}}
            if method == 'tools/list':
                tools = [{k: v for k, v in t.items() if not k.startswith('_')} for t in self._read_tools()]
                return {'jsonrpc': '2.0', 'id': mid, 'result': {'tools': tools}}
            if method == 'tools/call':
                params = msg.get('params') or {}
                name = params.get('name')
                tool = next((t for t in self._read_tools() if t['name'] == name), None)
                if tool is None:
                    return {'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32602, 'message': 'unknown tool (read-only stage): %r' % (name,)}}
                # fail closed: повторная обязательная классификация при вызове — наружу только READ (R-079)
                try:
                    cls = permission_level(tool.get('_permission') or '')
                except ValueError:
                    cls = 'blocked'
                if cls != 'read':
                    return {'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32602, 'message': 'tool not exported (read-only stage, class=%s): %r' % (cls, name)}}
                gw = _gw(self._gateway)
                arguments = params.get('arguments')
                args = arguments if isinstance(arguments, dict) else {}
                if str(tool.get('_source') or '').startswith('drmai'):
                    r = capability_export.call_export_tool(name, args, gateway=gw, manager=self._manager)
                else:
                    if gw is None:
                        return {'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32603, 'message': 'gateway unavailable'}}
                    r = gw.execute(tool['_capability'], params=args, confirmation_token=None)
                    if r.get('success') and r.get('status') == 'confirmation_required':
                        return {'jsonrpc': '2.0', 'id': mid, 'result': {
                            'content': [{'type': 'text', 'text': 'confirmation required (write/critical) — approve in drmAIcu UI'}],
                            'isError': True}}
                text = capability_export.redact(json.dumps(r, ensure_ascii=False, default=str))
                self._audit_tool_call(name, tool.get('_capability'), bool(r.get('success')))
                return {'jsonrpc': '2.0', 'id': mid, 'result': {
                    'content': [{'type': 'text', 'text': text}],
                    'isError': not bool(r.get('success')),
                }}
            return {'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32601, 'message': 'method not found: %s' % method}}
        except Exception as e:
            try:
                mid = msg.get('id') if isinstance(msg, dict) else None
            except Exception:
                mid = None
            return {'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32603, 'message': 'internal error: %s' % str(e)[:200]}}

    def handle_payload(self, raw):
        """HTTP/stdio payload (str|bytes|dict|list) → response object (dict|list|None). Malformed JSON → -32700."""
        if isinstance(raw, (bytes, bytearray)):
            try:
                raw = raw.decode('utf-8', 'replace')
            except Exception:
                raw = ''
        if isinstance(raw, str):
            try:
                msg = json.loads(raw)
            except ValueError:
                return {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'parse error'}}
        else:
            msg = raw
        if isinstance(msg, list):
            if not msg:
                return {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32600, 'message': 'invalid request: empty batch'}}
            return [r for r in (self.handle_message(m) for m in msg) if r is not None]
        return self.handle_message(msg)


def run_stdio(gateway=None, manager=None):
    """stdio loop: строки JSON-RPC из stdin → ответы в stdout (flush). До EOF. Аудит — в stderr (stdout только JSON-RPC).

    Windows: консоль может быть cp1252 — поэтому stdout переключаем в UTF-8 и пишем
    ensure_ascii=True (JSON-RPC по stdio ASCII-safe; не-ASCII → \\uXXXX, клиент раскодирует)."""
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    core = McpServerCore(gateway=gateway, manager=manager, stdio_mode=True, export_own=True)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        resp = core.handle_payload(line)
        if resp is None:
            continue
        sys.stdout.write(json.dumps(resp, ensure_ascii=True) + '\n')
        sys.stdout.flush()


def main():
    run_stdio()


if __name__ == '__main__':
    main()
