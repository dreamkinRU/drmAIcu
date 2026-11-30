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
| GET | `/api/mcp/health` | lane13: health всех внешних серверов `{sid: {healthy, latency_ms, ...}}` |
| POST | `/api/mcp/servers` | lane13: upsert внешнего сервера (validate + запись envelope servers.json; `autostart: true` — сразу start) |
| DELETE | `/api/mcp/servers/{sid}` | lane13: stop + удалить из servers.json (секреты остаются) |
| POST | `/api/mcp/servers/{sid}/restart` | lane13: restart (перечитывает конфиг и секреты) |
| GET | `/api/mcp/servers/{sid}/secrets` | lane13: keys секретов `mcp.<sid>` (read-only, значения не отдаём) |
| POST | `/api/mcp/servers/{sid}/secrets` | lane13: write-only запись в `core/plugins/secrets.py` (в ответе только keys) |
| DELETE | `/api/mcp/servers/{sid}/secrets/{key}` | lane13: удалить секрет |
| GET | `/api/mcp/server/tools` | lane15 R-079: экспортируемые наружу READ tools drmAIcu как MCP-server (name → capability → class read, read-only) |
| GET | `/api/mcp/server/export` | lane15 R-079: манифест server-export (transports stdio + rpc/sse, read_only stage, ide_config, tools_count, identity) |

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

`tests/test_mcp_transports.py` (SSRF loopback-only, stdio handshake, malformed-ответ, HTTP SSE/streamable), `tests/test_mcp_auth.py` (classify_tool, bridge, sanitize_env/redaction), `tests/test_mcp_client.py` (fake stdio MCP-server, регистрация capabilities, call через Gateway incl. confirmation, metrics, permissions persist), `tests/test_mcp_server.py` (READ-only export, JSON-RPC ошибки), `tests/test_mcp_api.py` (e2e: origin-guard 403 без Origin, start/call/permissions/export/metrics/rpc через TestClient), `tests/test_mcp_external.py` (lane13: envelope servers.json fail closed, секреты через secrets-модуль, stdio env + HTTP headers из секретов, SSRF allowlist, CRUD/restart/health_all, e2e REST).

## 7. External MCP servers — lane13 MCP2 (§8.3: R-077/R-078, issue #128)

- R-077 (MCP-клиент stdio): внешний MCP-сервер как «стычка» tools — `core/mcp/external.py` + `core/mcp/client.py`: launch stdio → initialize → tools/list → регистрация capabilities `mcp.<server>.<tool>` в Capability Gateway с классификацией read/write/critical (default critical, ADR-10); env дочернего процесса — минимальный allowlist + резолв secret-ref `{"secret": "NAME"}` / `${NAME}` **сначала из secrets store, затем из OS env**.
- R-078 (MCP over HTTP/SSE): управление соединениями sse/streamable — launch/stop/restart/health (`GET /api/mcp/health` — health_all), `headers` (например `Authorization: {"secret": "TOK"}`) резолвятся из secrets store и идут в HTTP-запросы; таймауты из `timeout_sec`.
- Секреты — ТОЛЬКО через `core/plugins/secrets.py` (`McpSecrets`, `data/plugins/secrets/mcp.<sid>.secrets.json`, права 0600): значения никогда не попадают в API/логи/journal — redaction SEC-02 (`SecretManager.redact` + `api.shared.redact_text` в `last_error`, env/headers в `GET /api/mcp/servers` маскируются `***`, URL без userinfo); запись write-only (`POST .../secrets` → в ответе только keys).
- Конфиг `data/mcp/servers.json` — STORAGE_CONTRACT §8.1 envelope `{owner: "mcp", schema_version: 1, data: {servers: [...]}}`; legacy top-level читается, миграция при записи; atomic write (tmp O_EXCL|O_NOFOLLOW → fsync → os.replace → fsync dir), fail closed на unknown schema_version (no downgrade) — `core/mcp/external.py::read_servers_file/write_servers_file`; runtime в .gitignore (в git только `data/mcp/README.md`).
- SSRF-guard: любой URL sse/streamable — только через `guards.validate_url` (схема http/https, без userinfo, без link-local/metadata/multicast/reserved) + loopback-only (`transports.validate_mcp_url`); при наличии `allowed_hosts` в конфиге сервера хост обязан быть в allowlist. Внешние (не-loopback) MCP-серверы запрещены политикой local-first.
- REST (все mutating — глобальный origin-guard SEC-01): см. таблицу §3 — `POST/DELETE /api/mcp/servers*`, `POST .../restart`, `GET /api/mcp/health`, `GET/POST/DELETE .../secrets*`. UI: вкладка MCP (`McpTab.tsx`) — add/delete сервера, restart, health, секреты (keys + write-only).
- Тесты: `tests/test_mcp_external.py` — envelope roundtrip/legacy/fail-closed, resolve_ref (secrets→os_env), stdio env из секретов (fake server echo), HTTP headers из секретов (fake HTTP echo), SSRF allowlist, CRUD/secrets, e2e REST incl. origin-guard 403.
## 8. drmAIcu как MCP-сервер — экспорт capabilities наружу (lane15, §8.3: R-079, issue #135)

Первый этап — **ТОЛЬКО READ** (fail closed): WRITE/CRITICAL не экспортируются, `tools/call` по ним → JSON-RPC -32602 «tool not exported (read-only stage)".

- `core/mcp/capability_export.py` — mapping capability → MCP tool schema с **обязательной классификацией** `export_class(record)`: экспортируется только класс `read` (`permission_level(permission) == 'read'`), иначе `blocked` и tool нет в `tools/list`. Свои READ tools `drmai_*`: `drmai_diagnostics` (версия/платформа, Gateway capabilities по уровням, внешние MCP-servers, identity), `drmai_updates_status` (read-only состояние обновлений из `core/updater`: versions/progress/journal-статус/`update_available` — без process lock и без записи journal), `drmai_repos_*` (repos READ — делегирование в Gateway capabilities `repos.*` с permission `repos.read`, policy auto). Поверх этого Gateway READ capabilities (builtin + plugins + внешние `mcp.<server>.<tool>`) экспортируются в `core/mcp/server.py::McpServerCore._read_tools`.
- Transports: stdio (`python -m core.mcp.server`) + SSE/streamable HTTP (`POST /api/mcp/rpc`, `GET /api/mcp/sse`) — как в MCP-02/03. В stdio-режиме аудит `tools/call` уходит в **stderr** (stdout — только JSON-RPC).
- Секреты — ТОЛЬКО через secrets-модуль (`core/plugins/secrets.py`, `data/plugins/secrets/mcp.<sid>.secrets.json`); ответы `tools/call` и аудит проходят redaction SEC-02 (`capability_export.redact` = `api.shared.redact_text` + SecretManager.redact по всем `mcp.*`) и OBS-01 (`core.obs` emit `mcp.server.tool_call`, без значений параметров).
- REST (read-only): `GET /api/mcp/server/tools` (список экспортируемых READ tools: name/capability/permission/cls/source/inputSchema), `GET /api/mcp/server/export` (манифест: protocol_version, transports stdio + http rpc/sse, read_only stage, ide_config, tools_count, identity). UI: McpTab — секция «Экспортируемые READ tools — R-079» (таблица tools + вызов через `POST /api/mcp/rpc`).
- Тесты: `tests/test_mcp_server_export.py` (unit: export_class fail closed, redact, handlers; McpServerCore: tools/list + tools/call fail closed; fake MCP client — stdio subprocess + e2e REST через TestClient; внешний fake MCP-server из `tests/mcp_fake_server.py`).

## Домен MCP (R-121) — волна 8 (lane43, issue #191)

Единый read-only доменный статус: `core/mcp/domain.py` (`mcp_domain_status(manager)`) + `GET /api/mcp/domain/status` (роутер `api/routes_mcp.py`, без side-effects — не вызывает `start_enabled`). Возвращает servers (только безопасные поля, без config/secrets), tools→capabilities mapping (`mcp.<server>.<tool>`), метрики `mcp.*` из OBS-01, ресурсы RAM/VRAM, targets §10.1 (`mcp_tool_call_latency_p50_ms_max`). UI: панель «Домен MCP» в McpTab. Тесты: `tests/test_lane43_mcp_domain.py`.
