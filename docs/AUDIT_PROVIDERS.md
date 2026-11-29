# AUDIT_PROVIDERS — R-066 · LOC-01 · P1 — инвентаризация провайдерного слоя (факты из кода)

**lane10 AUDIT, §8.1 Фаза 0, issue #125** · база `9793878` (v3.19.19 Model, 28.11.2026) · отчёт read-only: никаких изменений кода, только этот файл + `core/audit/` + `tests/test_audit_lane10.py` · валидаторы: `core/audit/__init__.py` (`provider_inventory`, `validate_provider_meta`, `classify_trigger`), тесты-инварианты: `tests/test_audit_lane10.py`.

Источники фактов (код, не документация): `agent_engine.py` (`PROVIDER_PROTOCOL_META:28`, `AgentEngine.__init__:417`, `_init_clients:528`, `_get_candidates:583`, `get_model_settings:642`, `_query_*:673/917/928/959/973`, `get_code_response:988`, `run_task:687`, `_ollama_chat_fallback:816`, `stream_task:1049`, `_resolve_default_model:1183`, `provider_protocols:444`, `fallback_chain:473`), `api/routes_providers.py`, `core/router/{matrix,quota,failover,triggers}.py`, `data/router/providers.json`.

## 1. Фактическая матрица провайдеров (9 штук, `agent_engine.py:28-56`)

| Провайдер | kind | protocol | streaming | auth | default URL / base | health_path | timeout_sec (meta) | ключ (config/env) |
|---|---|---|---|---|---|---|---|---|
| ollama | local | ollama-native | native | none | `http://127.0.0.1:11434` (`ollama_url`) | `/api/tags` | 120.0 | — |
| bionic | local | openai-compatible | sse | optional | `http://localhost:1235/v1` (`bionic_url`) | `/models` | 120.0 | `bionic_api_key` (default `lm-studio`) |
| lmstudio | local | openai-compatible | sse | optional | `http://localhost:1234/v1` (`lmstudio_url`) | `/models` | 120.0 | `lmstudio_api_key` (default `lm-studio`) |
| strata | local | openai-compatible | sse | optional | `http://127.0.0.1:47831/v1` (`strata_url`) | `/models` | 120.0 | `strata_api_key` (default `strata`) |
| groq | cloud | openai-compatible | sse | required | `https://api.groq.com/openai/v1` | `/models` | 60.0 | `groq_api_key` |
| openrouter | cloud | openai-compatible | sse | required | `https://openrouter.ai/api/v1` | `/models` | 60.0 | `openrouter_api_key` |
| together | cloud | openai-compatible | sse | required | `https://api.together.xyz/v1` | `/models` | 60.0 | `together_api_key` |
| huggingface | cloud | hf-inference | none | required | `https://api-inference.huggingface.co` | `/api/whoami-v2` | 60.0 | `hf_api_key` |
| gemini | cloud | gemini-native | native | required | `https://generativelanguage.googleapis.com/v1beta` | `/v1beta/models` | 60.0 | `gemini_api_key` |

- Включение (`agent_engine.py:417-426`): local всегда `True`; cloud — только при непустом ключе в config (`bool(config.get('<pid>_api_key'))`). Соответствие множествам router: `core/router/matrix.py:33-34` (`LOCAL_PROVIDERS`/`CLOUD_PROVIDERS`) — идентичны, проверяется тестом.
- Клиенты (`_init_clients:528-581`): ollama — `ollama.Client(host=...)`; openai-compatible — `AsyncOpenAI(base_url, api_key, timeout=120.0 local / 60.0 cloud)`; huggingface — dict `{api_key, timeout}` (без SDK-клиента). Cloud base_url захардкожены https (проверка валидатором: `base_url` cloud обязан https).
- Модели-кандидаты захардкожены в `_get_candidates:583-630` (ollama 1.5b/14b, groq 8b/70b, openrouter 2 free, gemini-1.5-flash, together 2, hf 2, локальные серверы с `model: ''`); judge — `_get_judge_model:632` (groq 70b → openrouter → together → ollama 14b). Seed-каталог failover: `data/router/providers.json` (tracked в git; tier local|cloud, `free` на модели; paid — только opt-in consent). Runtime-discovery моделей: `/api/tags` (`probe_local_models`, `matrix.py:85`, порт→провайдер `{1234: lmstudio, 1235: bionic, 47831: strata}`, `matrix.py:206-207`), `/models` для openai-compatible, `_resolve_default_model:1183` (первая non-embed модель, fallback `qwen2.5-coder:14b` / `default`).
- Health: `health_path` из meta + `provider_protocols():444` отдаёт `enabled`/`client_initialized`/`api_key_configured` (base_url проходит redaction `core/obs._redact`, SEC-02); REST: `POST /api/providers/ping` (`routes_providers.py:66`, parallel ThreadPoolExecutor ≤ 8, timeout 2.5 с / 3.0 с для gemini/hf, `KNOWN_PROVIDER_BASE` только groq/openrouter/together, прочие — через guarded_get + `validate_url`), `GET /api/{bionic,lmstudio,strata}/models` (timeout 4 с), `GET /api/ollama/models` (timeout 5 с), `GET /api/providers/protocols` (`routes_providers.py:187`, matrix + fallback_chain + run-metrics из engine).

## 2. Transport / streaming / таймауты — факты

- Streaming: ollama — native `stream=True` через executor + queue (`_ollama_chat_fallback:850`, `stream_task:1099-1130`); openai-compatible — SSE `stream=True` (`stream_task:1140-1155`); gemini — протокол `native`, но реализация `_query_gemini:928` НЕ стримит (POST `:generateContent`, в `stream_task` для gemini — ветка `else` → `run_task` целиком, `stream_task:1165-1176`); huggingface — `streaming: 'none'` (POST api-inference).
- Таймауты по слоям: meta local 120 / cloud 60 (`PROVIDER_PROTOCOL_META`); клиент `AsyncOpenAI(timeout=120/60)`; `run_task`→`get_code_response:988` вызывает `_query_model(..., timeout=120.0)` + `asyncio.wait_for` и ретрит только `asyncio.TimeoutError` (max_retries=2, sleep 2 с) — 429/401 НЕ ретраятся; в `stream_task` для cloud нет внешнего `wait_for` — держится только client timeout.
- Контекстные лимиты: только у ollama — `get_model_settings:642` (num_ctx clamp [512..131072], default `default_num_ctx`=8192; num_predict [128..16384], default 2048; temperature [0..2], default 0.25) передаются в `options` каждого `ollama.chat` (`:673-685`). У остальных 8 провайдеров `limits: None`. В matrix `context_tokens` заданы только seed-моделям ollama (32768, `matrix.py:44-73`); lookup фильтрует по контексту только если оба значения известны (`matrix.py:299`).

## 3. 429/401 → живой статус — факты

- Router-слой (единственный, где есть классификация): `core/router/triggers.py:50` `classify_error` — `'quota_429'` ТОЛЬКО при HTTP 429 (`SWITCH_TRIGGERS = {'quota_429'}`, `triggers.py:18`, ADR-12 §12.1 вариант A). 401/5xx/timeout/abort/context_overflow → `None` → `no_switch`, запуск НЕ переключается, ошибка возвращается (`failover.py` run-цикл). Circuit breaker per hop `provider:model`: trip при 429, cooldown 60 с (default, `DEFAULT_CONFIG`, `failover.py:37-42`), max_hops 3; `skip_breaker` в журнале.
- Квоты: `core/router/quota.py:29` `PROVIDER_LIMITS` (groq 30000 tok/h + 14400 req/day; openrouter 50 req/day; gemini 1500 req/day; hf/together без лимитов, together `free: False`); hard-stop коды `tokens_hour_exhausted` / `req_day_exhausted` / `daily_cost_cap_exceeded` (`consume:202`); авто-refresh из rate-limit headers (`apply_headers:269`, `_HEADER_MAP:39`); matrix lookup пропускает cloud с `hard_stopped` (`matrix.py:308`).
- Живой статус наружу: `GET /api/router/quota*`, `GET /api/failover/{status,explain,metrics,journal}` (breaker snapshot + quota + consent), journal `data/router/journal.jsonl` (append-only, redaction SEC-02, cap 5 МБ), OBS counters `router.*`. Paid — только явный opt-in (`consent.json`, `POST /api/failover/paid-consent`), silent fallback на paid нет.
- Engine-слой: `_ollama_chat_fallback:816` переключает ходы при ЛЮБОЙ ошибке (не только 429) — семантика отличается от router (429-only); `get_code_response` ретрит только timeout. 401 нигде не классифицируется как триггер — падает как обычная ошибка.

## 4. Расхождения doc-vs-code и риски

1. **SSRF-gate неполный на части GET-эндпоинтов** (`api/routes_providers.py`): `/api/bionic/models:21` и `/api/ollama/models:219` НЕ вызывают `guards.validate_url` (server-side GET на произвольный URL из config), тогда как `/api/lmstudio/models:36`, `/api/strata/models:51`, `POST /api/providers/ping:66` (guarded_get) и gateway-кэпы (`agent_engine.py:229-295`) — вызывают. Риск P2 (SEC-01): config-controlled SSRF на этих двух GET.
2. **Две семантики failover**: engine any-error chain (`_ollama_chat_fallback`) vs router 429-only (ADR-12 §12.1). Поведение зависит от того, какой слой вызван; 401/5xx не переключают router-цепочку вовсе. Нужно явно задокументировать оба слоя в ROUTER.md/FAILOVER.md (сейчас FAILOVER.md описывает только router).
3. **Таймаут cloud 60 с в meta не обеспечивается в run_task**: `get_code_response` передаёт 120 с в `wait_for`, реальный cap — client timeout 60 с; в stream для cloud внешнего таймаута нет (только client). Факт vs meta стоит зафиксировать.
4. **`limits: None` у 8 из 9 провайдеров** — контекстные лимиты есть только у ollama; matrix `context_tokens` только у seeds. Это входные данные для R-069 (LOC-02) и R-072 (LOC-06, OPEN).
5. **Ping для gemini/huggingface возвращает захардкоженный список моделей** (`routes_providers.py:106-121`), не live — в `provider_protocols`/matrix модели берутся из `/models`, `/api/tags`.
6. `run_history` — in-memory deque(maxlen=50) + `core.obs` (`_record_run:478`); после рестарта метрики теряются — ок для аудита, noted.

## 5. Приоритетный план исправлений (только новые файлы lane10; чужой код — read-only)

1. P2 — задокументировать (и при реализации R-069 закрыть) SSRF-gap: добавить `validate_url` в `/api/bionic/models` и `/api/ollama/models` (ссылка на R-066 находка 1; реализация — отдельная lane, т.к. `api/**` вне зоны lane10).
2. P2 — синхронизировать семантику failover между engine и router (429-only vs any-error) в доках ROUTER.md/FAILOVER.md + ADR-12 §12.1; 401 остаётся no-switch (fail closed).
3. P3 — зафиксировать в meta/доках реальные таймауты (client timeout как hard cap для stream; wait_for 120 только для run_task).
4. P3 — `provider_protocols()` уже отдаёт factual matrix; использовать её как вход R-069 (unification локальных провайдеров) и R-090 (VB-01, аудит 429/401/квот — см. §8.6).

Ссылки: R-066 (§8.1), dependent R-069..R-073 (§8.2), R-090 (§8.6), ADR-09/ADR-12/ADR-16 (§2), тесты-инварианты `tests/test_audit_lane10.py` + валидаторы `core/audit/__init__.py`.

## 6. Реализовано в v3.19.22 — lane17 LOCAL-CORE (issue #137): R-069..R-072

- R-069 (LOC-02): единый профиль локального провайдера — `core/providers_profile.py`; `agent_engine.PROVIDER_PROTOCOL_META` строится из него (unification AI-02, п.4.4 выше); REST `/api/providers/{profiles,policy,probe}`; UI ProvidersTab (профиль + health + деградации + TTFT).
- R-070 (LOC-03): ADR-09 ACCEPTED — local-first по умолчанию, cloud только opt-in `allow_cloud` (пометка в UI/логах) или quota 429 (ADR-12); matrix `lookup` `allow_cloud:false`.
- R-071 (LOC-04): VRAM/resources — `resource_view()`/claims с приоритетами screen>voice>agents>router через ResourceGovernor; `unsupported ≠ 0` (OBS-01); REST `/api/models/resources/*`; UI ModelsTab.
- R-072 (LOC-05): реестр моделей `core/model_registry.py` (`data/models/registry.json`, envelope STORAGE_CONTRACT §8.1); UI-редактор в ModelsTab; REST `/api/models/registry/*`.
- П.4.1 (SSRF-gap) закрыт в зоне lane17: `validate_url` добавлен в `/api/bionic/models` и `/api/ollama/models` (`api/routes_providers.py`).


## 7. Реализовано в v3.19.26 — lane19 QUOTA-AUDIT (issue #144): R-090 / QUOTA-01

- **Единый разбор 429/401/402/quota/rate-limit из recorded HTTP-ответов** — `core/router/quota.py::classify_response(status_code, headers, body, error)`: status (429 → `quota_exhausted` если в body quota-текст, иначе `rate_limited`; 401/403 → `auth_failed`; 402 → `quota_exhausted`; 5xx → `server_error`), body (`error.message/code/type`, `message/detail`), headers (`Retry-After` → `retry_after_sec`, `x-ratelimit-*` → remaining/limit/reset), error text. Класс: `quota_exhausted | auth_failed | rate_limited | server_error | unknown`. **Fail-closed: неизвестная ошибка → `unknown`, `is_quota=False` (НЕ считается quota)** — `QUOTA_ERROR_CLASSES = {quota_exhausted, rate_limited}`. Секреты не сохраняются: raw headers не пишутся (только числовые оценки), detail проходит redaction (SEC-02).
- **Учёт** — `QuotaTracker.record_error(provider, status_code?, headers?, body?, error?, source?)` / `error_audit(provider=None)`: daily/weekly счётчики, окна (UTC day / ISO week `%G-W%V`), источник (source: `ping`/`api`/…), `last`; state `data/router/quota.json` → `providers.<pid>.audit` (envelope STORAGE_CONTRACT §8.1, fail-closed на unknown schema); `remaining()` отдаёт поле `audit`. Никаких внешних вызовов — запись по recorded ответам/логам.
- **REST** (`api/routes_providers.py`): `GET /api/providers/quota-audit`, `GET /api/providers/quota-audit/{provider}`, `POST /api/providers/quota-audit/record` (mutating — глобальный `local_origin_guard`, SEC-01; без Origin → 403 `origin_required`); `GET /api/providers/profiles` несёт `quota_audit` (top-level список + per-row); `POST /api/providers/ping` пишет recorded не-200 ответы провайдеров (source=`ping`, fail-soft).
- **UI**: ProvidersTab `LocalCorePanel` — badges на провайдерах (QUOTA / RATE-LIMIT / AUTH / 5XX / ERR ×day, tooltip с last/source/retry-after/day/week) + маркер `R-090 QUOTA-AUDIT`; типы в `src/types/index.ts` (`QuotaErrorClass`, `ProviderQuotaAudit`, `ProvidersQuotaAuditResponse`, …).
- **OBS**: counter `router.quota.error:class=…,provider=…`, event `router.quota.error` (level `warning` при `is_quota`).
- **Тесты**: `tests/test_quota_audit.py` (classify incl. fail-closed unknown, day/week окна, персистентность envelope, no-secrets, e2e REST + fake-429 ping на loopback, UI-контракты); расширён `tests/test_router_quota.py` (ключ `audit` в state + no-secrets аудита). Без реальных облачных вызовов.
- **Документация**: `docs/ROUTER.md` §11; ROADMAP_CONSOLIDATED §8.6 R-090 → DONE + §13 LANE19-QUOTA-AUDIT; CHANGELOG append (CRLF). Версия НЕ повышена (релизер). `core/router/failover.py`/`triggers.py` (lane20) не тронуты — аудит наблюдательный, переключение по-прежнему ТОЛЬКО по quota 429 (ADR-12 §12.1).
