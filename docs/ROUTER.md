# Router (LLM-ROUTER) — drmAIcu

**Lane4 ROUTER Phase C (issue #108): R-050 / LLM-ROUTER-01 (capability matrix) + R-051 / LLM-ROUTER-02 (cloud quota tracker). ADR-12: local-first, переключение внутрь local НЕ автоматическое, единственный триггер ухода в cloud — quota 429 (R-053, отдельная lane4 FAILOVER).**

Матрица «задача → модель»: task × models × quotas × VRAM × success-rate. Локальные модели — дефолт; облако — только при давлении квоты/лимитов, секреты — только в OS credential store (SEC-02).

## 1. Компоненты

- `core/router/matrix.py` — `CapabilityMatrix`: `lookup(task) -> {"model", "provider", "reason", "latency_ms"}` (in-memory, ≤ 5 мс, без I/O), `record_result(task, model, ok, latency_ms, tokens)` — auto-update success-rate/attempts/latency, `probe_local_models(base_url)` — probe `/api/tags` (SSRF-guard `guards.validate_url`), `sync_from_engine(engine)`. Кэш: `data/router/matrix.json`.
- `core/router/quota.py` — `QuotaTracker`: `remaining(provider) -> {"tokens_hour": int|None, "req_day": int|None, "daily_cost_cap_usd": float|None, ...}`, `consume(provider, tokens, cost_usd)` — hard-stop, `apply_headers(provider, headers)` — auto-refresh из rate-limit headers (ADR-16). State: `data/router/quota.json`.
- `api/routes_router.py` — REST `/api/router/*`, регистрация одной строкой в `api/__init__.py` (`ALL_ROUTERS`), main.py монтирует сам.
- `src/components/tabs/RouterTab.tsx` — UI-таб «Роутер» (TabId `'router'`, кнопка в `Header.tsx`).

Модули `core/router/**` stdlib-only на import (тяжёлые зависимости — lazy внутри функций).

## 2. R-050 — capability matrix (lookup ≤ 5 мс)

`lookup(task)`: task = `{kind, context_tokens?, requires_vision?, requires_tools?}`, kind ∈ `chat|code|reasoning|vision|tools|summarize|long_context`.

1. Фильтр: `enabled`, capability superset (kind + vision/tools), `context_tokens ≤ context_window` (если известен).
2. VRAM-fit для local: `vram_gb + 1 GB reserve ≤ vram_free` (vram_free — кэш `obs.sample_resources()`, обновляется не чаще 5 с; `unsupported ≠ 0` → None, фильтр не применяется).
3. Quota для cloud: провайдер с `hard_stopped` (tokens_hour/req_day исчерпаны или daily cost cap достигнут) пропускается.
4. Скоринг: `10·success_rate + 1·latency_score − 5·cost + 1000·[local]` — local-first: локальный кандидат побеждает всегда, когда способен и проходит VRAM; cloud — только когда локального кандидата нет или он заблокирован. При равенстве — первый в матрице.
5. Пустой результат (нет кандидатов) — валидный ответ: `{model: "", provider: "", reason: "no candidate: ...", latency_ms}`.

`record_result(...)` обновляет attempts/successes/total_latency_ms/total_tokens модели и глобальные счётчики, персистит matrix.json и пишет метрики (ниже). Метрика цели: `local_model_utilization_rate ≥ 80%` (доля local в total tokens/runs).

## 3. R-051 — cloud quota tracker (hard-stop, без silent paid-fallback)

Лимиты free-tier (переопределяются через `QuotaTracker(limits=...)`):

| Провайдер | tokens/hour | req/day | free |
|---|---|---|---|
| groq | 30 000 | 14 400 | да |
| openrouter | — | 50 (free-модели) | да |
| gemini | — | 1 500 | да |
| huggingface | — | — | да |
| together | — | — | нет (paid) |

- `remaining(provider)` — остатки по часовому/дневному окнам (UTC), `daily_cost_cap_usd` (cap из конфига; `None` = без cap), флаги `hard_stopped`/`reason`. None = лимит неизвестен/∞.
- `consume(provider, tokens, cost_usd)` — hard-stop: при превышении любого лимита возвращает `{ok: False, code: tokens_hour_exhausted|req_day_exhausted|daily_cost_cap_exceeded}` и НЕ списывает; иначе списывает и персистит state. Никакого silent fallback на paid — только явный hard-stop (fail closed).
- `apply_headers(provider, headers)` — ADR-16: `x-ratelimit-remaining-tokens/-requests` и др. обновляют оценки `remaining` (берётся min из локального счёта и header).
- Метрика цели: `cloud_quota_burn_rate < 30k tok/h` (Groq free) — gauge `router.quota.burn_tokens_per_hour.<provider>`.

## 4. REST API (`api/routes_router.py`)

Mutating POST защищены глобальным `local_origin_guard` (require_origin=True, SEC-01/R-014); все ответы `{'success': ...}`; correlation ID — из `X-Correlation-ID` в `core/obs`.

| Метод | Endpoint | Назначение |
|---|---|---|
| GET | `/api/router/status` | сводка: matrix stats + quota всех провайдеров + router-метрики + VRAM |
| GET | `/api/router/matrix` | модели матрицы (capabilities/VRAM/ctx/success-rate/avg latency) |
| POST | `/api/router/lookup` | body `{task}` → decision (не мутирует state) |
| POST | `/api/router/result` | body `{task, provider, model, ok, latency_ms, tokens}` → record_result |
| POST | `/api/router/sync` | body `{url?}` → probe локального сервера + sync кандидатов engine |
| GET | `/api/router/quota` | remaining всех провайдеров |
| GET | `/api/router/quota/{provider}` | remaining одного провайдера |
| POST | `/api/router/quota/consume` | body `{provider, tokens, cost_usd?}` → hard-stop семантика |
| POST | `/api/router/quota/headers` | body `{provider, headers}` → ADR-16 auto-refresh |
| POST | `/api/router/quota/reset` | body `{provider?}` → сброс state |

## 5. Хранение (STORAGE_CONTRACT §8.1)

`data/router/matrix.json`, `data/router/quota.json` — envelope `{owner: "core/router", schema_version: 1, data}`, запись только через `guards.atomic_write_json`, чтение fail-closed через `guards.load_json_storage`, `storage_write_guard` блокирует перезапись при unknown schema_version. Каталог задокументирован в `data/router/README.md`; runtime-файлы в `.gitignore`. Секретов в файлах нет (SEC-02).

## 6. Метрики (core/obs, OBS-01)

- counters: `router.lookup`, `router.result:provider=…,ok=…`, `router.quota.consume:provider=…`, `router.quota.hard_stop:provider=…,code=…`;
- gauges: `router.lookup_ms.last`, `router.local_model_utilization_rate`, `router.quota.burn_tokens_per_hour.<provider>`;
- events: `router.lookup`, `router.result`, `router.quota.consume`, `router.quota.hard_stop` (level warning), `router.quota.headers`, `router.quota.reset`.

## 7. UI

`RouterTab.tsx` (TabId `'router'`, кнопка «Роутер» в Header): карточки метрик, lookup-форма (kind/context/vision/tools) → decision с reason и latency_ms + запись результата ok/fail, таблица матрицы моделей, таблица quota с прогресс-барами и HARD-STOP-чипами, кнопка Sync (probe `/api/tags`).

## 8. Тесты

`tests/test_router_matrix.py` (lookup ≤ 5 мс, capability/VRAM/quota-фильтры, local-first, record_result + персистентность envelope + fail-closed unknown schema, probe fake-server: норма/пусто/битый JSON/таймаут/SSRF), `tests/test_router_quota.py` (remaining/consume hard-stop по tokens_hour/req_day/cost cap, сброс окон, headers, no-secrets, burn-rate < 30k), `tests/test_router_api.py` (e2e TestClient: read-only 200, mutating без Origin → 403 origin_required, lookup/result/quota/sync через fake-server). Без реальных облачных вызовов.

## 9. Вне объёма (lane4 FAILOVER)

`core/router/failover.py` (R-052, цепочка local → cloud free → cloud paid, circuit breaker) и `core/router/triggers.py` (R-053, триггер 429-only + `router explain`) — отдельная lane, здесь не реализуются.
