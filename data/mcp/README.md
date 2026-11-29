# data/mcp — runtime-данные внешних MCP-серверов (lane3 MCP, lane13 MCP2 R-077/R-078, issue #128)

В git лежит только этот README. Runtime-файлы создаются автоматически и НЕ коммитятся (см. `.gitignore`: `data/mcp/servers.json`, `data/mcp/*.tmp`).

## Runtime-файлы

- `servers.json` — конфиг внешних MCP-серверов, STORAGE_CONTRACT §8.1 envelope `{owner: "mcp", schema_version: 1, data: {servers: [...]}}` (чтение legacy top-level `{"schema_version": 1, "servers": [...]}`, миграция при записи; atomic write tmp O_EXCL|O_NOFOLLOW → fsync → os.replace → fsync dir; fail closed на unknown schema_version, no downgrade). Запись — только через `core/mcp/external.py` (`write_servers_file`) и REST `POST/DELETE /api/mcp/servers*` (origin-guard SEC-01). Каждая запись: `id` (`^[a-z][a-z0-9_-]{0,63}$`), `transport` (`stdio|sse|streamable`), для stdio — `command`/`args`/`cwd`, для sse/streamable — `url` (только `guards.validate_url` + loopback, при наличии `allowed_hosts` — хост обязан быть в allowlist), `env`/`headers` со ссылками на секреты `{"secret": "NAME"}` / `${NAME}`, `enabled`, `timeout_sec`, `tool_permissions` (override класса read|write|critical).
- Секреты НЕ хранятся в `servers.json` — только ссылки. Значения — в `data/plugins/secrets/mcp.<sid>.secrets.json` (0600) через `core/plugins/secrets.py` (`core/mcp/external.py::McpSecrets`); запись write-only через `POST /api/mcp/servers/{sid}/secrets`, чтение — только keys (`GET .../secrets`); redaction в логах/API (SEC-02).

## Управление

`core/mcp/external.py` (`ExternalServerOps`): upsert/remove/enabled, launch/stop/restart, `health_all`; REST `api/routes_mcp.py` (`GET /api/mcp/health`, `POST /api/mcp/servers`, `DELETE /api/mcp/servers/{sid}`, `POST /api/mcp/servers/{sid}/restart`, `GET/POST/DELETE /api/mcp/servers/{sid}/secrets*`); UI — вкладка MCP (`McpTab.tsx`).

См. `docs/MCP_INTEGRATION.md` (§2 конфиг, §7 external servers lane13) и `tests/test_mcp_external.py`. В тестах runtime НЕ используется — моки/fixtures (tmp_path).
