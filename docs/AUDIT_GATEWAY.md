# AUDIT_GATEWAY — R-067 · SKILL-01 · P1 — аудит Capability Gateway и plugin-контрактов (факты vs PLUGIN_API_CONTRACT.md)

**lane10 AUDIT, §8.1 Фаза 0, issue #125** · база `9793878` (v3.19.19 Model, 28.11.2026) · отчёт read-only: только этот файл + `core/audit/` + `tests/test_audit_lane10.py` · валидаторы: `core/audit/__init__.py` (`permission_level`, `minimum_policy`, `validate_capability_row`, `validate_confirmation_item`), тесты: `tests/test_audit_lane10.py`.

Источники: `agent_engine.py:20-410` (`CAPABILITY_ID_RE:20`, `GATEWAY_TTL_SECONDS:22`, `validate_params:87`, `GATEWAY_POLICY_BY_LEVEL:62`, `CapabilityGateway:135-410`), `core/plugins/{api,permissions,confirmations,models,registry,manager,routes,events,secrets,loader}.py`, `api/routes_agents.py:35-72`, `plugins/repos/{plugin.json,plugin.py}`, контракты: `docs/PLUGIN_API_CONTRACT.md`, `docs/PLUGIN_SYSTEM.md`.

## 1. Схема capability (факты)

- ID: regex `^[a-z][a-z0-9_]*\.[a-z0-9_.]+$` (`agent_engine.py:20`), namespace `<plugin|agent|mcp>.<name>`; дубликат регистрации → `ValueError` (`CapabilityGateway.register`, `:188`).
- Два реестра в одном gateway: builtin (`agent.*`, `mcp.*` — регистрируются прямо в `gw._caps`) и plugin (`<plugin_id>.<cap>` — через `PluginManager.exec`, `agent_engine.py:331-360` partition по первой точке → `mgr.exec`). MCP tools регистрируются в engine-gateway при старте сервера: `mcp.<server>.<tool>` (`core/mcp/client.py:352-402`, см. AUDIT_MCP.md).
- Params schema: валидация `validate_params` (type/required/enum/minimum/maximum/minItems/maxItems/items, `agent_engine.py:87-123`) применяется ТОЛЬКО к builtin-кэпам (`_execute_builtin:362`). Plugin-кэпы (`register_capability`, `core/plugins/api.py:119`) schema не имеют — params проверяет только `isinstance(dict)` (`api.py:186`); MCP-кэпы регистрируются со `schema={'type':'object'}` (`client.py:373`) — реальный `inputSchema` из `tools/list` наружу показывается (`GET /api/mcp/tools`), но gateway-ом НЕ валидируется. Это вход для R-074 (SKILL-02, schema-validated params).
- Встроенные кэпы engine: `agent.context.read`, `providers.status`, `models.list` — все READ/auto (`_register_builtin:156-187`); все read-only (safe_path внутри BASE, validate_url, без ключей в ответ).

## 2. Классификация доступа READ/WRITE/CRITICAL (факты)

- `permission_level` (`core/plugins/permissions.py:21-35`): по суффиксу action — `read`→READ; `write`,`sync`→WRITE; `merge`,`delete`→CRITICAL; плюс hardcoded `CRITICAL_PERMISSIONS = {'repos.remote.delete', 'repos.history.drop'}` (`:10-13`); `sandbox.net.*`/`sandbox.fs.*`→WRITE (`:17-19`, allowlist для SANDBOX Phase D); неизвестный action → `ValueError` (fail closed).
- Политика gateway: `GATEWAY_POLICY_BY_LEVEL = {read: auto, write: confirm, critical: critical}` (`agent_engine.py:62`). Для plugin-кэпов minimum: `_minimum_policy` (`core/plugins/api.py:23-30`) = та же таблица, плюс allowlist `AUTO_CONFIRMED_CAPABILITIES = {('repos','repos.sync')}` (`:19-21`) — `repos.sync` (WRITE) выполняется AUTO как замена sync.bat (решение 26.11.2026, задокументировано в HANDOFF/PLUGIN_API_CONTRACT §6). Эффективная политика = `max(requested, minimum)` (`_effective_policy:153`); регистрация со слабой политикой отклоняется (`register_capability:119-151`), permission обязан быть объявлен в манифесте.
- Grants: `PermissionManager` (`permissions.py:38+`), персист `data/plugins/permissions.json`; при install выдаются только READ (`manager.py` `install(grant_read=True)` → `grant_all_of_level(READ)`); WRITE/CRITICAL — явно через `PUT /api/plugins/{id}/permissions` (валидируется по манифесту, `manager.py` `permissions_put`). Необъявленное в манифесте → отказ.

## 3. Single-use токены и журнал (факты)

- `ConfirmationManager` (`core/plugins/confirmations.py`): token `secrets.token_urlsafe(24)`, TTL 900 с (15 мин, `TTL_SECONDS:11`), привязка к `(plugin, capability, permission, policy)` + `params_hash = sha256({p,c,a})` (`:59`); `consume:96` сверяет контекст и params_hash и вынимает token — single-use; повтор/expired/чужие params → `ConfirmationError`.
- Два стора: engine-gateway in-memory (`CapabilityGateway.__init__` `ConfirmationManager(path=None)`, `:148`) для builtin + MCP-кэпов — подтверждения через `POST /api/agents/capabilities/confirmations/{cid}` (`api/routes_agents.py:67`); plugin manager — персистентный `data/plugins/confirmations.json`, подтверждения через `POST /api/plugins/confirmations/{cid}/approve|reject` (`core/plugins/routes.py:116-133`, `manager.py:440`). Pending-списки раздельные (`/api/agents/capabilities/confirmations` vs `/api/plugins/{pid}/confirmations`).
- Журнал: `ActivityJournal` `data/plugins/activity/{global,<id>}.jsonl` (append-only, rotate 2000 строк, `events.py:46-144`); события `confirmation_required`/`capability_ok`/`capability_failed`/`confirmation_approved`/`confirmation_rejected`, значения секретов маскируются `secrets.redact` → `***REDACTED***` (`secrets.py:74`, `api.py` `log`). Отдельно journal роутера: `data/router/journal.jsonl` (redaction `redact_obj`, cap 5 МБ, `core/router/failover.py:209`).

## 4. Соответствие PLUGIN_API_CONTRACT.md фактическому коду

| Пункт контракта | Код | Статус |
|---|---|---|
| §2 манифест: required `id,name,version,description,api_version,entry_point,permissions` | `REQUIRED_FIELDS`, `validate_manifest` (`models.py:13,88`) | OK |
| §2 `entry_point` — один .py, без `/\.` | `models.py:105-107` | OK |
| §2 settings_schema типы string/number/boolean/enum | `models.py:112-120` | OK |
| §3 api_version major-compat | `api_compatible` (`models.py:123`) | OK |
| §4 хуки `initialize/start/stop/health/uninstall` | `manager.py` `_start` | OK |
| §5 ctx: log/settings/secrets/publish/subscribe/state/register_capability | `core/plugins/api.py` PluginAPI | OK (все методы на месте) |
| §6 exec: running → registered → granted → policy (auto/confirm/critical) | `api.py:177` `call`, `manager.py:430` `exec`, `routes.py:256` | OK |
| §6 minimum policy READ auto / WRITE confirm / CRITICAL critical + allowlist | `api.py:19-30` | OK (allowlist = только `repos.sync`) |
| §6 single-use token TTL 15 мин, привязка к params | `confirmations.py` | OK |
| §7 уровни `*.read`/`*.write`/`*.merge`,`*.delete` | `permissions.py:21-35` | OK + расширение: `sync`→WRITE и `sandbox.*`→WRITE (в контракте не описаны — дополнить) |
| §9 секреты: 0600, write-only REST, redaction | `secrets.py`, `routes.py:209-247` | OK |
| §10 REST `/api/plugins/*` + origin-guard | `routes.py:13-48` (`validate_local_browser_origin`, loopback + порты 5173/8080) | OK |
| §13 builtin in-process / сторонние isolated_process (framed JSON-RPC) | `manager.py` `_start`, `worker_process.py`; Resource Governor 8 workers / 16 calls | OK |

Repos-плагин: манифест `plugins/repos/plugin.json` — permissions `['repos.read','repos.write','repos.sync']`, api_version `1.0`; 17 capabilities в `plugin.py:153-195` (8 READ/auto: diagnostics/status/log/branches/remote/diff/read_file/sync_preview/rebase_state/patch_status/last_sync — считать по коду; 6 WRITE/confirm: add/commit/push/pull/fetch/checkout/rebase_continue/rebase_abort; `repos.sync` WRITE-level но policy auto через allowlist).

## 5. Находки и риски

1. **P3 (cosmetic)**: `CapabilityGateway.list_capabilities()` для plugin-кэпов отдаёт `'level': pc.get('permission')` (`agent_engine.py:321`) — т.е. level = полная строка permission (`repos.write`), а не `write`; `policy` при этом корректен (из `api.capabilities()`). Читатели API (`/api/agents/capabilities`) видят несогласованный level.
2. **P2 (reviewed, но требования)**: `AUTO_CONFIRMED_CAPABILITIES` — WRITE-операция `repos.sync` без подтверждения при вызове через gateway/engine. Задокументировано как осознанное исключение; риск — любой вызывающий (включая MCP-агента) получает auto-WRITE; оправдано только для UI-кнопки Sync. Рекомендация: держать allowlist пустым для внешних вызовов (R-074).
3. **P3**: два раздельных pending-стора подтверждений (engine in-memory vs plugin persisted) — UI/аудит должны смотреть оба эндпоинта; после рестарта engine-подтверждения теряются (by design).
4. **P2 → R-074**: params schema не валидируется для plugin/MCP-кэпов на уровне gateway — только builtin; MCP `inputSchema` не применяется.
5. **P3**: `CRITICAL_PERMISSIONS` захардкожены и не пересекаются с манифестом repos (там нет `remote.delete`/`history.drop`) — страховочная таблица; `.merge`/`.delete` ловятся по суффиксу в любом случае.

## 6. Приоритетный план (вход для Phase 2, без изменения чужого кода в этой lane)

1. P3 — исправить `level` в `list_capabilities` для plugin-кэпов (или задокументировать) — тикет под R-074 (SKILL-02, §8.3): контракт скилла = переиспользование существующего механизма, не новый.
2. P2 — формализовать allowlist auto-WRITE в контракте §6 (сейчас только комментарий в коде/HANDOFF).
3. P2 — единый вью pending-подтверждений (engine + plugins) для аудита/UI.
4. P2 — schema-validated params для plugin/MCP caps (R-074), включая применение MCP `inputSchema`.

Ссылки: R-067 (§8.1), dependent R-074..R-076 (§8.3), ADR-10 (§2), `docs/PLUGIN_API_CONTRACT.md`, `docs/PLUGIN_SYSTEM.md`, тесты `tests/test_audit_lane10.py` + `tests/test_plugins_v1_audit.py`.
