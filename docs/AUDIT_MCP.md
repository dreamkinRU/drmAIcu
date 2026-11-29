# AUDIT_MCP — R-068 · MCP-01 · P2 — исследование MCP: transport (stdio первым), модель уровней, tools → capabilities READ/WRITE/CRITICAL

**lane10 AUDIT, §8.1 Фаза 0, issue #125** · база `9793878` (v3.19.19 Model, 28.11.2026) · отчёт read-only: только этот файл + `core/audit/` + `tests/test_audit_lane10.py` · валидаторы: `core/audit/__init__.py` (`mcp_tool_capability`, `validate_mcp_server_cfg`, `validate_mcp_url`), тесты: `tests/test_audit_lane10.py`.

Источники: `core/mcp/transports.py`, `core/mcp/client.py`, `core/mcp/auth.py`, `core/mcp/server.py`, `api/routes_mcp.py`, `docs/MCP_INTEGRATION.md` (R-042..R-045 / MCP-01..04, ADR-10), runtime-конфиг `data/mcp/servers.json` (в .gitignore).

## 1. Transport — stdio первым (факты)

- Транспорты: `stdio` (default в `validate_server_cfg` и `make_transport`, `client.py:56-95`, `transports.py:293-300`), `sse`, `streamable`. Протокол `MCP_PROTOCOL_VERSION = '2024-11-05'` (`transports.py:20`), `DEFAULT_TIMEOUT = 30.0` (`:21`).
- stdio (`StdioTransport`, `transports.py:72-207`): subprocess с `stdin/stdout/stderr` pipes, newline-delimited JSON-RPC, `start_new_session` на POSIX; handshake при старте: `initialize` (timeout `min(timeout_sec, 30)`) → `notifications/initialized` → `tools/list` (`client.py:154-190`); health = JSON-RPC `ping` (5 с, `transports.py:302`); ответы с чужим id пропускаются, malformed-строки считаются (`malformed_count`), закрытие stdout → `transport_closed`; stderr tail 50 строк с redaction.
- env дочернего процесса — минимальный allowlist (`BASE_ENV_ALLOWLIST`, `transports.py:23-28`: PATH, SYSTEMROOT, TEMP, …) + явный резолв из OS env: literal | `${VAR}` | `{"secret": "NAME"}` (`auth.sanitize_env`, `auth.py:105-133`); имена резолвнутых переменных пишутся в obs, значения — нет; в API/логах env маскируется (`redacted_server_cfg`, `auth.py:135-150`: env → `***`, userinfo из URL вырезается).
- HTTP (sse/streamable, `HttpTransport`, `transports.py:209-291`): POST JSON-RPC, ответ JSON или SSE (`data:`), **loopback-only**: `validate_mcp_url` (`transports.py:37-64`) = `guards.validate_url` (http/https, без userinfo, без link-local/metadata/multicast/reserved — SEC-01) + DNS-резолв хоста, ВСЕ адреса обязаны быть loopback. Local-first: внешние MCP-серверы запрещены политикой, не только SSRF-гейтом. Malformed-ответы → `McpTransportError` + счётчик; `notify` для HTTP — no-op.
- Конфиг серверов `data/mcp/servers.json`: валидация `validate_server_cfg` (`client.py:56-95`) — id `^[a-z][a-z0-9_-]{0,63}$`, transport enum, stdio требует `command`, sse/streamable требуют loopback url, `env` object, `tool_permissions` значения из `read|write|critical`; дубликаты id → error; невалидные записи помечаются `state: error`, не роняют остальных.

## 2. Модель уровней и как MCP tools → capabilities (факты)

- Классификация tool (`auth.classify_tool`, `auth.py:58-74`): override из `tool_permissions` в конфиге сервера побеждает; иначе эвристика по токенам имени (substring): `CRITICAL_VERBS` (delete/drop/remove/purge/merge/reset/destroy/wipe/rm/uninstall/revert, `:29`) → critical; `WRITE_VERBS` (write/create/update/edit/set/apply/run/exec/execute/push/commit/move/rename/mkdir/touch/install/patch/save/send/call, `:30`) → write; `READ_VERBS` (read/get/list/search/query/show/stat/inspect/describe/lookup/view/peek/diff/fetch/load, `:28`) → read; **default = critical** (fail closed, ADR-10).
- Bridge в permission gateway (`auth.tool_permission`, `auth.py:76-80`): `BRIDGE_ACTION = {read: 'read', write: 'write', critical: 'delete'}` (`:26`) → permission `mcp.<server>.<read|write|delete>`; `permission_level` (`core/plugins/permissions.py:21`) даёт read/write/critical соответственно; policy = `read→auto, write→confirm, critical→critical` (зеркало `GATEWAY_POLICY_BY_LEVEL`).
- Capability ID: `mcp.<server>.<tool>` через `sanitize_id` ([a-z0-9_], `auth.py:82-85`) — совместим с `CAPABILITY_ID_RE`.
- Регистрация: при `start` сервера `tools/list` → `register_capabilities` (`client.py:355-402`) в engine-gateway: `AgentCapability(cap_id, permission, handler, schema={'type':'object'}, source='mcp:<server>')`; дубликат → pop + re-register. Stop → `unregister_server` (prefix `mcp.<server>.`). Вызов — ТОЛЬКО через gateway: `McpClientManager.call` (`client.py:471-478`) → `gw.execute` → READ auto, WRITE/CRITICAL → `confirmation_required` (single-use token TTL 15 мин + params-hash, `core/plugins/confirmations.py`). `GET /api/mcp/tools` показывает capability/permission/cls/level/policy/input_schema; `PUT /api/mcp/permissions` персистит override в servers.json и перEREGISTER-ит кэпы; drift виден в `GET /api/mcp/permissions` (`synced`).
- Identity: единый principal `drmAIcu-local`, scopes `mcp.read/write/critical`, без секретов (`auth.identity`, `auth.py:48-56`).
- Метрики: `mcp_tool_call_latency_p50/p95/count`, цель p50 ≤ 150 мс (`client.py:480-490`); ring-буфер 500 латентностей на соединение (`call_tool:218-247`).
- REST (`api/routes_mcp.py`): `GET /api/mcp/{overview,servers,tools,permissions,export,metrics,config-path}`, `GET /api/mcp/servers/{sid}/health`, `POST /api/mcp/servers/{sid}/{start,stop}`, `POST /api/mcp/tools/call`, `PUT /api/mcp/permissions`, `POST /api/mcp/rpc`, `GET /api/mcp/sse`; mutating — под origin-guard SEC-01.

## 3. Server-export (drmAIcu как MCP-server, MCP-02/R-043)

- `python -m core.mcp.server` (stdio, `server.py:152`), `POST /api/mcp/rpc` (streamable), `GET /api/mcp/sse`; `GET /api/mcp/export` отдаёт IDE-конфиг.
- Экспортируются ТОЛЬКО READ capabilities gateway как tools (`McpServerCore._read_tools`, `server.py:51-77`); `tools/call` для write/critical → `isError: true` «confirmation required» (ручное подтверждение в UI drmAIcu), то есть наружу мутаций нет. JSON-RPC ошибки: -32700 parse, -32600 invalid, -32601 method, -32602 unknown tool, -32603 internal; batch поддержан; notifications без ответа.

## 4. Находки и риски

1. **P2 — эвристика классификации substring**: `classify_tool` ищет вхождение глагола в ANY токене имени (`v in p`), например `get_asset` содержит `set` → write (ложное повышение — безопасно), а пропуск опасного глагола (например, `clear_history`) → default critical (fail closed, ок). Override в `servers.json` позволяет понизить класс до read — доверенная граница (runtime-файл в .gitignore, но меняется через UI/REST PUT).
2. **P2 → R-077**: MCP `inputSchema` из `tools/list` показывается в API, но НЕ валидируется gateway-ом при вызове (schema кэпа = `{'type':'object'}`) — см. также AUDIT_GATEWAY находку 4 (R-074).
3. **P3**: stdio-сервер — локальный процесс с обрезанным env, но без OS-sandbox до Phase D (R-060/R-061, SANDBOX-01/02) — это уже в threat model (`auth.THREAT_MODEL`, `MCP_INTEGRATION.md` §5); HTTP-транспорты loopback-only.
4. **P3**: `HttpTransport.notify` — no-op; SSE-парсер читает только `data:` строки; ответы с чужим id в stdio пропускаются (interleaving устойчив).
5. **P3**: при недоступном engine-gateway MCP call → `gateway_unavailable`; регистрация кэпов молча пропускается (`_gw()` None → 0) — health/overview это видно по `tools_count`/state.

## 5. План (вход для §8.3, Phase 2)

1. R-077 (MCP-02, P1): stdio-клиент — подключение внешнего MCP-сервера как источника tools; текущий stdio-first transport уже готов (handshake/health/env-изоляция), осталось «недоверенные данные» (R-078 — вывод MCP без веры, см. issue-tracker формулировку R-077).
2. R-078 (MCP-03, P2): управление HTTP/SSE — уже loopback-only; добавить launch/stop/health и redaction в логах на уровне UI (код готов).
3. R-079 (MCP-04, P3): экспорт capabilities наружу — уже READ-only; добавить диагностику/версию обновлений.
4. P2 — применить `inputSchema` tools к валидации params в gateway (вместе с R-074); ужесточить/задокументировать эвристику `classify_tool` (список глаголов + override как единственный способ понизить critical→read).

Ссылки: R-068 (§8.1), dependent R-077..R-079 (§8.3), ADR-10 (§2), `docs/MCP_INTEGRATION.md`, тесты `tests/test_audit_lane10.py` + `tests/test_mcp_*.py`.
