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
