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

## 10. Lane17 LOCAL-CORE (issue #137): R-069..R-072 — профиль локального провайдера, ADR-09, VRAM, реестр моделей

**ADR-09 ACCEPTED:** local-first жёстко; облачный провайдер — только явный opt-in (`allow_cloud: true` в settings.json, видимая пометка `[ADR-09]` в логах engine и бейдж в ProvidersTab) либо fallback по quota 429 (ADR-12, владелец failover-lane). Реализация: `core/providers_profile.py` (`policy(config)`), `agent_engine.py` (`_get_candidates` — локальные первые, cloud только при opt-in; `PROVIDER_PROTOCOL_META` строится из `providers_profile.protocol_meta_all()` — unification AI-02), `core/router/matrix.py` (`lookup` поддерживает `task.allow_cloud: false` → cloud исключён, `why=cloud:opt-in(ADR-09)`; `stats().policy`).

- **R-069 (LOC-02)** — единый профиль: `core/providers_profile.py` (`LOCAL_PROFILES`/`CLOUD_PROFILES`: kind/protocol/streaming/auth/health_path/timeout/limits/limits_bounds/capabilities; `probe()` tags+openai с SSRF-guard `guards.validate_url`; `health_snapshot()` — локальные пингуются, cloud НЕ пингуется; `ttft_stats()` из `core.obs` runs; деградации ok/degraded/offline/cloud_off с подсказками). REST: `GET /api/providers/profiles`, `GET /api/providers/policy`, `POST /api/providers/probe` (sync в matrix + реестр). UI: ProvidersTab `LocalCorePanel`.
- **R-071 (LOC-04)** — VRAM/resources: `providers_profile.resource_view()` (VRAM/RAM из `obs.sample_resources`, claims, приоритеты потребителей `screen > voice > agents > router`, ResourceGovernor concurrency read-only; **unsupported ≠ 0** по OBS-01: без GPU `vram=null`, admit fail-open с `vram_unknown`). `register_claim()`/`release_claim()`/`admit_local_model()` (governor call-slot + VRAM-claim). REST: `GET /api/models/resources`, `POST /api/models/resources/{claim,release}`. UI: ModelsTab `ResourcesPanel`.
- **R-072 (LOC-05)** — модельный реестр: `core/model_registry.py` — размер, квант, последнее использование (`touch` из `agent_engine._record_run`), назначения (`purposes`: chat/vision/stt/tts/code); персистентность `data/models/registry.json` — envelope STORAGE_CONTRACT §8.1 (owner `core/model_registry`, schema_version=1, atomic, fail closed), runtime в `.gitignore`. REST: `GET /api/models/registry` (+merge с matrix), `POST /api/models/registry/{upsert,remove,touch}`. UI: ModelsTab `RegistryPanel` (редактор). Фундамент для §8.4/§8.5.
- SSRF: все URL исходящих запросов — `guards.validate_url`; в lane17 закрыт gap аудита R-066 п.4.1 (`/api/bionic/models`, `/api/ollama/models` теперь тоже validate_url). Mutating POST — глобальный `local_origin_guard` (require_origin=True).
- Тесты: `tests/test_providers_profile.py`, `tests/test_model_registry.py` (fake-server, SSRF, claims/приоритеты, envelope fail-closed, e2e origin-guard 403/200).

## 11. Lane21 ROUTER-TASK (issue #146): R-093 / ROUTE-02 — роутинг по типу задачи

- `TASK_KINDS += stt/tts/screen`; `screen` роутится через vision-контур (R-086): `TASK_KIND_CAPS = {'screen': ('vision',)}`; `task_kinds()` -> `[{kind, required_capabilities, label}]`.
- Дефолтные локальные stt/tts-модели (ollama `whisper-large-v3` / `kokoro-82m`); `_guess_capabilities` угадывает stt/tts по имени (whisper, kokoro/piper/xtts/bark/melo/tts).
- Merge из `core/model_registry` (lazy read-only, `_registry_entry`/`_effective`): `purposes` -> capabilities, `size_gb` -> VRAM-лимит (если в matrix `vram_gb=None`). Приоритет локальных (ADR-09) и `allow_cloud` opt-in — как в R-050.
- `simulate(task)` — read-only: decision + полный reason trace (`trace`: score по кандидатам, skipped с why: capability/context_window/vram/quota/cloud:opt-in), без записи stats/obs/matrix.json. `lookup` = `_evaluate` + `_decide` + счётчик/obs (поведение прежнее, <= 5 мс).
- REST: `GET /api/router/tasks` (read-only: типы задач + policy + overview per kind), `POST /api/router/simulate` (origin-guard, body `{task}` -> decision + trace). `GET /api/router/matrix` — у моделей появилось поле `purposes`.
- UI RouterTab: select kind (включая stt/tts/screen), кнопка «Simulate (trace)» -> таблица trace (selected / skip why), панель task -> model overview, колонка Purposes в матрице моделей.
- Тесты: `tests/test_router_matrix_task.py` (task kinds, stt/tts/screen, allow_cloud opt-in, registry merge VRAM/purposes, simulate read-only, e2e REST origin-guard).
## 11. Lane19 QUOTA-AUDIT (issue #144): R-090 / QUOTA-01 — аудит лимитов/ошибок провайдеров
- `core/router/quota.py::classify_response(status_code, headers, body, error)` — единый разбор recorded HTTP-ответа: status (429 → `quota_exhausted` при quota-тексте в body, иначе `rate_limited`; 401/403 → `auth_failed`; 402 → `quota_exhausted`; 5xx → `server_error`), body (`error.message/code/type`, `message/detail`), headers (`Retry-After`, `x-ratelimit-*` → `retry_after_sec` + `remaining/limit/reset_sec`), error text. Класс: `quota_exhausted | auth_failed | rate_limited | server_error | unknown`. **Fail-closed: unknown НЕ считается quota** (`QUOTA_ERROR_CLASSES = {quota_exhausted, rate_limited}`, `is_quota=False` для остальных).
- `QuotaTracker.record_error(...)` / `error_audit(provider=None)` — state `providers.<pid>.audit` в `data/router/quota.json`: `{total, by_class, sources, last, day{date,total,quota_events,by_class}, week{week,total,quota_events,by_class}}`; окна UTC day / ISO week (сброс при смене); `remaining()` включает `audit`. Без внешних вызовов (по recorded ответам/логам); секреты не сохраняются (только числовые rate-limit оценки, detail redacted SEC-02).
- OBS: counter `router.quota.error:class=…,provider=…`, event `router.quota.error` (warning при is_quota).
- REST (`api/routes_providers.py`): `GET /api/providers/quota-audit`, `GET /api/providers/quota-audit/{provider}`, `POST /api/providers/quota-audit/record` (mutating, origin-guard SEC-01); `/api/providers/profiles` → `quota_audit` (top-level + per-row); `POST /api/providers/ping` записывает recorded не-200 (source=`ping`).
- UI: ProvidersTab LocalCorePanel — badges (QUOTA / RATE-LIMIT / AUTH / 5XX / ERR ×day) + маркер `R-090 QUOTA-AUDIT`; типы `src/types/index.ts`.
- Failover (lane20) не тронут: переключение ТОЛЬКО по quota 429 (ADR-12 §12.1); аудит — наблюдательный. Тесты: `tests/test_quota_audit.py` + расширение `tests/test_router_quota.py`.

## 12. Lane28 MODEL-MGMT (issue #158, §9.1): R-095 Local Model Manager + R-097 бенчмарки + R-098 VRAM-advisor

- **R-095 (LOCAL-01)** — `core/models/manager.py` (`LocalModelManager`): скачивание GGUF через `huggingface_hub` (lazy-import, `pip install huggingface_hub`) с прогрессом (bytes_done/bytes_total, throttle-save 0.5с) и отменой (threading.Event между chunk'ами, partial `*.tmp` удаляется); кэш `data/models/cache/<repo_id>/<filename>`; удаление; импорт в Ollama (`POST /api/create`, Modelfile `FROM <abs>`). State `data/models/manager.json` — envelope STORAGE_CONTRACT §8.1 (owner `core/models/manager`, schema_version=1, atomic, fail closed на unknown schema); после restart активные jobs → `interrupted`. Новые модели → `core/model_registry.py` (provider `llamacpp`, kind `local` через `EXTRA_LOCAL_KINDS`, source `manager`, поле `file`). REST (`api/routes_providers.py`): read-only `GET /api/models/manager`, `GET /api/models/manager/jobs`; mutating `POST /api/models/manager/{download,import-ollama,cancel,delete}` — `check_local_browser_request(require_origin=True)` + глобальный `local_origin_guard` (SEC-01). HF-токен — только в `Authorization`-заголовке исходящего запроса (и в `HfApi` при резолве default-файла), никогда в state/логи/obs (SEC-02); исходящие URL — `guards.validate_url` + валидация каждого redirect-hop (SSRF). UI: ModelsTab `ManagerPanel`.
- **R-097 (LOCAL-03)** — `core/models/bench.py`: tok/s + TTFT на детерминированных fixtures (`data/models/bench/fixtures.json`, в git; temperature=0) против локальных серверов — Ollama `POST /api/chat` (NDJSON) и OpenAI-compatible `POST /v1/chat/completions` (SSE); base_url — `validate_url`. История `data/models/bench/history.json` (envelope owner `core/models/bench`, cap 200). REST: `GET /api/models/bench`, mutating `POST /api/models/bench/run`. Метрики OBS-01: `models.bench.run` (event), `models.bench.runs` (counter), gauges `models.bench.ttft_sec.last` / `tps.last` / `tokens.last`. UI: `BenchPanel`.
- **R-098 (LOCAL-04)** — `core/models/vram_advisor.py`: автоподбор `n_gpu_layers` = floor(budget / (layer_gb + kv_gb/layers)) под свободную VRAM (замер `obs.sample_resources`, nvidia-smi) − reserve 1 GB − claims R-071; эвристика: веса = params_b × bpp(quant) (или size_gb), архитектура hidden ≈ 4096·(pb/7)^0.25, layers ≈ 32·(pb/7)^0.5, KV = 4·layers·hidden·ctx·1.25. Mode: full / partial / cpu; **unsupported ≠ 0 (OBS-01)** → fail-open `n_gpu_layers=-1` (все слои, llama.cpp). REST: read-only `GET /api/models/advisor`, mutating `POST /api/models/advisor/recommend` (рекомендация в UI перед запуском; launch args `{n_gpu_layers, n_ctx}`). Метрики: `models.advisor.recommend`, `models.advisor.recommendations`, gauge `models.advisor.n_gpu_layers.last`. UI: `AdvisorPanel`.
- Тесты: `tests/test_model_manager.py`, `tests/test_model_bench.py`, `tests/test_vram_advisor.py` (23: envelope fail-closed, cancel/delete, token не в state/obs, bench-парсеры, advisor режимы, e2e origin-guard 403/200).

## R-096 — единый Inference Router (lane34, волна 7)

- `matrix.route(task)` — единая точка: `lookup()` + envelope `sse-v1` + `required_capabilities` + `allow_cloud`/`allow_cloud_effective` + `local_first`.
- `TASK_KINDS` расширены: `judge`, `fast` (caps: fast→chat, judge→reasoning).
- Глобальный no-cloud toggle: `settings.json → allow_cloud`; `matrix.global_allow_cloud()` (кэш по mtime). Если toggle не задан — обратная совместимость (task.allow_cloud решает).
- SSE: `core/router/envelope.py` — `event()/sse_line()/decision_event()`, формат `data: {"envelope":"sse-v1",...}

`.
- REST (read-only): `GET /api/router/route/default?kind=...`, `GET /api/router/envelope`. UI: чип no-cloud в RouterTab.
