# MCP_INTEGRATION — MCP (Model Context Protocol) в drmAIcu

Phase B, §4.3 ROADMAP_CONSOLIDATED: R-042..R-045 (MCP-01..04), ADR-10 (MCP bidirectional). Реализация: `core/mcp/` (client.py, server.py, transports.py, auth.py), REST `api/routes_mcp.py`, UI `src/components/tabs/McpTab.tsx` (таб «MCP»), конфиги `data/mcp/servers.json` (runtime, в .gitignore), тесты `tests/test_mcp_*.py`.

## 1. Архитектура (local-first)

- MCP-01 (R-042) — MCP client adapter: внешние MCP-servers (filesystem, playwright, git, …) подключаются как capabilities `mcp.<server>.<tool>` в Capability Gateway (R-018, `agent_engine.py`). Исполнение — строго через Gateway: READ auto, WRITE/CRITICAL → confirmation (single-use token, TTL 15 мин, params-hash). Метрика: `mcp_tool_call_latency_p50` ≤ 150 ms (`GET /api/mcp/metrics`).
- MCP-02 (R-043) — MCP server export: drmAIcu сам становится MCP-server для внешних IDE (Cursor, Claude Desktop, Cline) через stdio (`python -m core.mcp.server`) и streamable HTTP (`POST /api/mcp/rpc`, `GET /api/mcp/sse`). Только READ capabilities экспортируются как tools на первом этапе; мутирующие операции — отдельное ручное подтверждение в Gateway и наружу не отдаются.
- MCP-03 (R-044) — transports: stdio (по умолчанию) + SSE + streamable HTTP. launch/stop/health (`POST /api/mcp/servers/{id}/start|stop`, `GET /api/mcp/servers/{id}/health`). Изоляция секретов: env дочернего процесса — только allowlist системных переменных + явный резолв `${VAR}` / `{"secret": "NAME"}` из OS env; значения секретов маскируются в API и логах (SEC-02 redaction). SSRF: любой URL MCP-сервера проходит `guards.validate_url` (SEC-01), для sse/streamable дополнительно требуется loopback (`validate_mcp_url`). Malformed-ответы MCP-сервера → `McpTransportError`, ядро не падает.
- MCP-04 (R-045) — auth & permission bridging: единый формат identity (`{"principal": "drmAIcu-local", ...}`, без секретов), sync permissions (классификация tool → `mcp.<server>.<action>` регистрируется в Gateway; PUT `/api/mcp/permissions` меняет override и перeregister-ит). Default CRITICAL для всех нераспознанных MCP tools (ADR-10).

## 2. Конфиг внешних MCP-серверов — data/mcp/servers.json

Каталог `data/mcp/` — runtime, в .gitignore (как data/plugins/). Создаётся автоматически; пример:

```json
{
  "schema_version": 1,
  "servers": [
    {
      "id": "fs",
      "name": "filesystem",
      "transport": "stdio",
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "/path/to/root"],
      "env": {"API_TOKEN": {"secret": "MCP_FS_TOKEN"}},
      "enabled": true,
      "timeout_sec": 30,
      "tool_permissions": {"read_file": "read", "write_file": "write"}
    },
    {
      "id": "local-remote",
      "transport": "streamable",
      "url": "http://127.0.0.1:9000/mcp",
      "enabled": false
    }
  ]
}
```

Правила: `id` — `^[a-z][a-z0-9_-]{0,63}$`; `transport` — `stdio|sse|streamable`; для stdio обязателен `command`; для sse/streamable обязателен `url`, который обязан пройти `validate_mcp_url` (http/https, без userinfo, без link-local/metadata/multicast/reserved, и только loopback); `env` — object, значения либо литералы, либо `${OS_ENV}` / `{"secret": "OS_ENV_NAME"}` (резолвятся из OS env при launch, в логи/API не попадают); `tool_permissions` — override класса `read|write|critical` для отдельных tools. Внешние (не loopback) MCP-серверы запрещены политикой local-first — только явно настроенные пользователем loopback/stdio.

## 3. REST API (api/routes_mcp.py, в ALL_ROUTERS)

| Метод | Endpoint | Назначение |
|---|---|---|
| GET | `/api/mcp/overview` | servers + tools + metrics + identity (read-only) |
| GET | `/api/mcp/servers` | список серверов (конфиг redacted, state, tools_count) |
| POST | `/api/mcp/servers/{sid}/start` | launch + initialize + tools/list + регистрация capabilities |
| POST | `/api/mcp/servers/{sid}/stop` | stop + unregister |
| GET | `/api/mcp/servers/{sid}/health` | ping + latency_ms |
| GET | `/api/mcp/tools` | tools → capability, permission, level, policy, input_schema |
| POST | `/api/mcp/tools/call` | `{server, tool, params, confirmation_token}` → строго через Gateway (WRITE/CRITICAL → confirmation_required) |
| GET | `/api/mcp/permissions` | identity + rows (tool→permission→level→policy, synced) + threat_model |
| PUT | `/api/mcp/permissions` | `{server, tool_permissions}` — persist в servers.json + re-register |
| GET | `/api/mcp/export` | конфиг IDE: `{"mcpServers": {"drmAIcu": {"command": "python", "args": ["-m", "core.mcp.server"], "cwd": ...}}}` |
| GET | `/api/mcp/metrics` | `mcp_tool_call_latency_p50/p95/count` (цель p50 ≤ 150 ms) |
| POST | `/api/mcp/rpc` | streamable HTTP JSON-RPC (initialize/tools/list/tools/call; read-only tools; SSE-ответ при `Accept: text/event-stream`) |
| GET | `/api/mcp/sse` | SSE endpoint (`event: endpoint` → `/api/mcp/rpc`) |
| GET | `/api/mcp/config-path` | путь к servers.json |

Все mutating `/api/mcp/*` проходят глобальный origin-guard SEC-01 (main.py, require_origin=True) — см. `/api/security/audit`. Формат ответов как у остального API: `{'success': True, ...}` / `{'success': False, 'error': ..., 'code': ...}`.

## 4. Server export для IDE (MCP-02)

Cursor / Claude Desktop / Cline — конфиг (stdio, read-only tools на первом этапе):

```json
{
  "mcpServers": {
    "drmAIcu": {
      "command": "python",
      "args": ["-m", "core.mcp.server"],
      "cwd": "<путь к корню drmAIcu>"
    }
  }
}
```

Тот же сниппет отдаёт `GET /api/mcp/export`. Tools экспортируются только с level READ из `GET /api/agents/capabilities`; `tools/call` для write/critical возвращает `isError` с требованием подтверждения в UI drmAIcu. Malformed JSON-RPC → ошибки -32700/-32600/-32601/-32602/-32603, процесс не падает.

## 5. Threat model (MCP-04 / R-045)

- auth bridging — единый identity `drmAIcu-local`; server-export только stdio + loopback HTTP; mutating REST под origin-guard SEC-01; секреты не в identity и не в логах (SEC-02).
- sync permissions — класс tool фиксируется при регистрации в Gateway (read/write/critical, default critical); WRITE/CRITICAL исполняются только через confirmation single-use token TTL 15 мин; drift детектируется в `GET /api/mcp/permissions` (synced).
- malicious MCP-server — malformed-ответы не роняют ядро; env дочернего процесса минимален, секреты резолвятся явно и маскируются; удалённые серверы только loopback (SSRF `validate_url` + loopback-only); OS-level sandbox вынесен в SANDBOX-01/02 (R-060/R-061, Phase D).

## 6. Тесты

`tests/test_mcp_transports.py` (SSRF loopback-only, stdio handshake, malformed-ответ, HTTP SSE/streamable), `tests/test_mcp_auth.py` (classify_tool, bridge, sanitize_env/redaction), `tests/test_mcp_client.py` (fake stdio MCP-server, регистрация capabilities, call через Gateway incl. confirmation, metrics, permissions persist), `tests/test_mcp_server.py` (READ-only export, JSON-RPC ошибки), `tests/test_mcp_api.py` (e2e: origin-guard 403 без Origin, start/call/permissions/export/metrics/rpc через TestClient).
