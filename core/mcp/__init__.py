# -*- coding: utf-8 -*-
"""core.mcp — MCP-интеграция drmAIcu (Phase B, §4.3: R-042..R-045 / MCP-01..04).

- client.py — MCP client adapter: внешние MCP-servers → capabilities Capability Gateway (R-018).
- server.py — MCP server export: drmAIcu как MCP-server для внешних IDE (только READ на первом этапе).
- transports.py — stdio + SSE + streamable HTTP; launch/stop/health; SSRF-gate (loopback-only для удалённых); malformed-ответы не роняют ядро.
- auth.py — auth & permission bridging (единый формат identity, sync permissions MCP↔Gateway, изоляция секретов, redaction).

Local-first: stdio — по умолчанию; SSE/streamable — только loopback; внешние MCP-servers — только явно настроенные пользователем в data/mcp/servers.json.
"""
MCP_MODULE_VERSION = '1.0'
