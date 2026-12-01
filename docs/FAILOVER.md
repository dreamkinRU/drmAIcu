# FAILOVER — роутер моделей: цепочка local → cloud free → cloud paid (R-052/R-053)

Lane4 FAILOVER, Phase C (issue #109, ROADMAP_CONSOLIDATED §5.2, ADR-12/ADR-16, §12.1). Local-first (ADR-09 §2): локальные ресурсы первыми, автоматического переключения внутри local нет; в cloud уходим ТОЛЬКО по quota 429.

## Политика переключения — строго 429-only (R-053, ADR-12 §12.1 вариант A)

Единственный триггер переключения по цепочке — HTTP 429 (quota/rate-limit) на текущем hop. `core/router/triggers.py: classify_error()` возвращает `'quota_429'` только при status 429; timeout, обрыв соединения (abort), 5xx, context_overflow, сообщение об ошибке без статуса 429 — переключения НЕ вызывают (никаких эвристик). Вариант B (fallback on [rate_limit, quota_exhausted, timeout, 5xx, context_overflow] + YAML-список профилей) отклонён §12.1; никакого YAML-fallback-списка в реализации нет.

## Цепочка и circuit breaker (R-052)

- Порядок: `local` (ollama, strata, lmstudio, bionic) → `cloud free` (groq/openrouter/together/huggingface/gemini, free-модели) → `cloud paid` (те же cloud, платные модели) — paid ТОЛЬКО при явном opt-in (consent, по умолчанию ВЫКЛ; нет silent fallback на paid, ADR-16).
- Каталог — seed `data/router/providers.json` (в git); runtime — `data/router/{config,consent,journal}.json(l)` (в .gitignore).
- Circuit breaker per hop (`provider:model`): после 429 hop открывается на `cooldown_sec` (60 с по умолчанию), внутри cooldown hop пропускается (`skip_breaker` в журнале), после cooldown — снова одна попытка. `max_hops` = 3 попытки на запрос.
- Все попытки видны: journal `data/router/journal.jsonl` (append-only, redaction SEC-02, cap 5 МБ) + события/counters `core/obs` (`router.failover.hop|switch|no_switch|skip|exhausted`, `router.hops`, `router.switches`, `router.breaker.*`, `router.non_trigger_failures`, `router.runs`) с correlation IDs (X-Correlation-ID, OBS-01).
- `router explain` (R-053 приёмка) — `GET /api/failover/explain`: куда уйдёт запрос и почему (цепочка с reason, breaker, quota, первичный hop от matrix, исключённые paid).

## Поверх контрактов параллельной lane (issue #108, R-050/R-051)

`core/router/failover.py` лениво и опционально использует `core/router/matrix.py` (`lookup(task) -> {model, provider, reason, latency_ms}`, `record_result(...)`) и `core/router/quota.py` (`remaining(provider)`, `consume(provider, tokens, cost_usd)`) — ветка работает и до мерджа lane4 ROUTER. `matrix.py`/`quota.py` этой lane НЕ тронуты.

## REST (api/routes_failover.py, один роутер в ALL_ROUTERS, main.py не меняется)

| Метод | Endpoint | Назначение |
|---|---|---|
| GET | `/api/failover/status` | config (redacted), consent, цепочка + breaker, quota, ресурсы RAM/VRAM |
| GET | `/api/failover/explain?task=...` | router explain: куда и почему уйдёт запрос; политика 429-only |
| GET | `/api/failover/metrics?limit=` | router.* counters/gauges + события OBS + цели (max_hops/cooldown/quota_429_only) |
| GET | `/api/failover/journal?limit=` | журнал переключений (уже redacted) |
| POST | `/api/failover/simulate` | демо/тесты: fake-провайдер по script (429/timeout/abort/5xx), без сети |
| POST | `/api/failover/run` | live-прогон prompt по цепочке через agent_engine (read-only) |
| POST | `/api/failover/paid-consent` | явный opt-in/opt-out cloud paid (consent.json + journal + counter) |
| POST | `/api/failover/reset-breakers` | сброс breaker (всех или одного hop) |

Mutating POST — под глобальным `local_origin_guard` (main.py, SEC-01) + локальной проверкой; без Origin → 403 `origin_required`; видны в `GET /api/security/audit`. Все ответы `{'success': ...}` с `correlation_id`.

## Безопасность

- Все исходящие URL провайдеров — через `guards.validate_url` (SSRF, SEC-01; link-local/metadata/private без allowlist отклоняются).
- API-ключи — ТОЛЬКО env `DRMAICU_<PROVIDER>_API_KEY` или OS credential store (keyring, lazy); `data/router/keys/` — в .gitignore, ключи не пишутся в git/journal/obs (`core/router/failover.py: resolve_api_key`, redaction SEC-02 в journal и OBS-полях).
- Cloud paid — строго opt-in через UI/POST, по умолчанию ВЫКЛ.

## UI

Вкладка «Роутер» (`src/components/tabs/FailoverTab.tsx`, TabId `failover`, кнопка в Header): цепочка hops с tier/breaker/reason, политика 429-only, consent на paid, симуляция цепочки (пресеты: 429→switch, timeout/500→no switch, все 429→exhausted), метрики router.*, журнал переключений, сброс breaker'ов.

## Тесты

`tests/test_failover_triggers.py` (429-only классификация, rate-limit headers), `tests/test_failover_chain.py` (fake-провайдеры: 429 → switch + breaker/cooldown, timeout/abort/5xx/context_overflow → нет переключения, max_hops, consent, explain, journal redaction), `tests/test_failover_api.py` (e2e REST slim без nicegui: read-only, 403 без Origin, simulate/consent/reset-breakers, security/audit), `tests/test_failover_ui.py` (UI-wiring контракты). Запуск: `python -m pytest tests -q`.

## R-091 (lane20 FALLBACK-CHAIN, issue #145) — авто-цепочка local → cloud-A → cloud-B

Автоматическая цепочка переключения поверх R-052: `local` (Ollama / LM Studio / BIONIC / STRATA) → `cloud-A` (cloud free) → `cloud-B` (следующий cloud; cloud paid — только с consent, как выше).

- **Триггеры переключения.** Любой hop: HTTP 429 (quota, ADR-12 §12.1) — безусловно. Для `local`-hop дополнительно `local_unavailable` (health: abort/connection — сервер не отвечает) и `timeout` — **opt-in** политикой `local_switch_triggers` в `data/router/config.json` (дефолт `[]` — строгий 429-only, ADR-12 вариант A; для cloud-hop правило не меняется). См. `core/router/triggers.py`: `classify_hop_error(tier, ...)`, `should_switch_hop(...)`, `LOCAL_SWITCH_TRIGGERS`/`ALL_SWITCH_TRIGGERS`.
- **ADR-09 allow_cloud.** Без opt-in (`allow_cloud=false`) цепочка не участвует в cloud — только local hops; cloud-hops попадают в `excluded` с причиной `ADR-09`. Приоритет: `task['allow_cloud']` → `data/router/config.json['allow_cloud']` → `settings.json['allow_cloud']` → дефолт. См. `FailoverRouter._allow_cloud` (`core/router/failover.py`).
- **Health pre-check** (`health_check: true`): перед local-hop — probe (`providers_profile.probe_provider`, SSRF-guard `validate_url`, loopback/private ок; fail-open — без base_url hop не пропускается). DOWN → hop пропускается (`skip_health` в journal, событие `router.failover.skip_health` + счётчик `router.health.skipped` в OBS), в `max_hops` не считается, breaker не трипается.
- **Политика настраивается** (`data/router/config.json`, whitelist в `save_config`): `chain_order` (порядок провайдеров `'provider'` / `'provider:model'`; пусто — matrix primary первым + порядок каталога), `max_hops`, `cooldown_sec`, `allow_cloud`, `local_switch_triggers`, `health_check`. Дефолт — из продукта (каталог `data/router/providers.json` + `DEFAULT_CONFIG`).
- **Наблюдаемость (OBS-01).** Каждый hop: journal `data/router/journal.jsonl` (`hop_ok`/`switch`/`no_switch`/`skip_breaker`/`skip_health`/`exhausted`, redaction SEC-02) + события `router.failover.*` с `correlation_id` + счётчики `router.runs`, `router.hops`, `router.switches`, `router.local_switches:trigger=...`, `router.breaker.*`, `router.health.skipped`, `router.non_trigger_failures`; gauges `router.chain.len`, `router.last_latency_ms`. `GET /api/failover/explain` и `/api/failover/status` показывают политику: `allow_cloud`, `switch_triggers` (429-only), `local_switch_triggers`, `all_switch_triggers`, `chain_order`, `health_check`, `cooldown_sec`, `max_hops`.
- **Тесты**: `tests/test_failover_chain.py` (+12 R-091: allow_cloud-gate, local timeout/local_unavailable switch, cloud остаётся 429-only, health skip, chain_order, политика в explain/status), `tests/test_failover_triggers.py` (+7: `classify_hop_error` / `should_switch_hop` / константы).

## R-183 CLOUD-QUOTA-FAILOVER (ADR-16, wave 10, issue #231) — free-tier трекинг + цепочка local → cloud free → cloud paid

Backend-only поверх R-091 (failover-цепочка) и R-171 (quota ledger, `data/quota/ledger.db`). Без UI, без version bump.

- **Free-tier лимиты провайдеров** (`core/router/quota.py: PROVIDER_LIMITS`): Groq 30k tok/h + 14.4k req/day, OpenRouter 50 req/day, Gemini 1500 req/day, HuggingFace free, Together — задаются через `QuotaTracker(limits=...)`. Auto-refresh из rate-limit headers ответа (`apply_headers`: `x-ratelimit-remaining-tokens/-requests`, `x-ratelimit-reset-*`, `Retry-After` на 429) — берётся min из локального счётчика и header. State: `data/router/quota.json` (STORAGE_CONTRACT §8.1 envelope, fail-closed на unknown schema; секреты не хранятся).
- **Hard-stop семантика, НЕТ silent fallback на paid**: `consume()` при исчерпании — `ok=False, code='tokens_hour_exhausted'|'req_day_exhausted'|'daily_cost_cap_exceeded'`, счётчики НЕ списываются; daily cost cap — отдельный hard-stop. Cloud paid в цепочке — только явный opt-in consent (ADR-09), как и в R-091.
- **Failover-цепочка** `local → cloud free → cloud paid` (R-091/R-052): 429 на любом hop → switch + breaker cooldown + запись cooldown в quota-ledger (R-171); при исчерпании цепочки — counter `router.failover.exhausted`.
- **Router matrix skip**: cloud-модель с hard-stop пропускается с `why=quota:<reason>`, после 429-cooldown — `why=ledger:cooldown` / `why=ledger:<reason>` (`core/router/matrix.py`).
- **OBS-метрики**: `router.quota.consume`, `router.quota.hard_stop` (labels provider/code), `router.quota.headers`, `router.quota.error`, gauge `router.quota.burn_tokens_per_hour.<pid>`; `router.failover.switch/hop/exhausted`, `router.switches`, `router.breaker.trips`.
- **Алерты при исчерпании free-tier** (`core/alerts.py: BUILTIN_RULES`, R-123 поверх): builtin critical-алерты `cloud-free-tier-exhausted` (counter `router.quota.hard_stop*`) и `failover-chain-exhausted` (counter `router.failover.exhausted`) — применяются всегда, помимо пользовательских правил в `data/obs/alerts.json`.
- **Тесты**: `tests/test_r183_cloud_quota_failover.py` (9) — unit (hard-stop codes, no silent paid, headers auto-refresh → hard-stop, matrix skip `quota:*`/`ledger:*`, builtin-алерты) + fake-HTTP интеграционные (loopback ThreadingHTTPServer: 429+Retry-After/x-ratelimit → switch → cooldown в ledger → алерт; all-429 → exhausted → алерт).
