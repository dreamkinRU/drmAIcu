# Observability (OBS-01) — drmAIcu

Структурированные события и метрики ядра: `core/obs.py` (stdlib-only на уровне import) + read-only REST-эндпоинты в `api/routes_system.py`. Контракт безопасности: redaction через `api.shared.redact_text` (SEC-02), секреты — только в OS credential store.

## События (core/obs.py)

Каждое событие: `{seq, ts (UTC ISO), kind, level, correlation_id, message, fields}`. Всё redacted: message проходит `redact_text`, поля — по значению (secret-like ключи `password|token|secret|api_key|authorization|...` маскируются целиком в `***`).

- Correlation IDs: `X-Correlation-ID` запроса (валидный `[A-Za-z0-9_-]{1,64}`) или генерируется (`new_correlation_id()`); contextvar `bind_correlation_id()` / `current_correlation_id()`.
- Retention: in-memory ring buffer `MAX_EVENTS = 1000` + prune по возрасту `MAX_EVENT_AGE_SEC = 6h`; счётчики метрикbounded (`MAX_COUNTERS`), история запусков `MAX_RUNS = 100`.
- Emit: `obs.emit(kind, message, level, correlation_id, **fields)`; query: `obs.query(limit, kind, correlation_id, level, search)`.

## Метрики

`obs.record_run({mode, provider, model, elapsed_sec, ttft_sec, tokens, tps, provenance})` — история запусков LLM (AI-02 TTFT / AI-03 provenance), counter `llm.runs`, gauges `llm.ttft_sec.last` / `llm.tps.last`, событие `llm.run`. `obs.snapshot_metrics()` — counters, gauges, runs, ресурсы, retention, uptime.

Ресурсы `obs.sample_resources()`: RAM (Windows — `GlobalMemoryStatusEx`, Linux — `/proc/meminfo`), VRAM (`nvidia-smi`). Принцип «unsupported ≠ 0»: на неподдерживаемой платформе отдаётся `{'supported': false, 'used_gb': null, 'total_gb': null}`, а не `0.0`.

## REST (read-only)

| Метод | Endpoint | Назначение |
|---|---|---|
| GET | `/api/obs/events?limit=&kind=&correlation_id=&level=&search=` | события ring buffer; correlation запроса — из `X-Correlation-ID`, возвращается в ответе |
| GET | `/api/obs/metrics` | counters/gauges, история запусков LLM (TTFT + provenance), ресурсы RAM/VRAM (`supported` флаги), retention, uptime |

Оба эндпоинта сами пишут событие `api.obs.events` / `api.obs.metrics` с correlation ID запроса. Mutating-методов нет (guard `local_origin_guard` распространяется на mutating `/api/*`).

## Интеграции

- PLUG-02 (R-017): `startup_plugins()` после `load_all()` гоняет `PluginManager.self_check()` и эмитит `plugins.self_check` (ok/checks/status_counts).
- AI-02 (R-019): `agent_engine._record_run` → `obs.record_run` из `stream_task` / `stream_council` / `stream_pipeline`; матрица протоколов и fallback-цепочка — `GET /api/providers/protocols`.
- AI-03 (R-020): provenance в meta-событиях SSE и в `GET /api/agents/runs` (режим, провайдер/модель, `prompt_sha256`, агенты/judge/критерии/winner, шаги pipeline).

## UI

Статусы/метрики потребляют read-only эндпоинты напрямую из табов: PluginsTab («Диагностика»), ProvidersTab («Протоколы провайдеров»), ModelsTab (TTFT по моделям), AgentsTab («Запуски агентов — provenance»).

## R-094 (lane21, issue #146) — метрики vibe-циклов поверх OBS-01

`core/obs.py` (аддитивно, существующие метрики не тронуты): `obs.vibe_metrics(base_dir=None)` — read-only читает state vibe-циклов через `core.vibe.load_state` (без записи/инициализации loop; fail-open: нет state/ошибка чтения -> `{'available': False, 'error': ...}`):

- счётчики: `runs_total`, `runs_success`, `applied`, `escalations`, `cancelled`, `heal_retries`, `first_iteration_success`;
- rates: `first_iteration_success_rate`, `success_rate`;
- задержки run'ов: `avg_run_duration_sec`, `last_run_duration_sec` (по `created_at`/`finished_at`);
- стоимость: `tokens_total`, `cost_usd_total` (сумма по run'ам, если они пишут `tokens`/`cost_usd`).

`obs.snapshot_metrics()` отдаёт ключ `vibe` + gauges `vibe.first_iteration_success_rate` / `vibe.success_rate` / `vibe.avg_run_duration_sec` / `vibe.tokens_total` / `vibe.cost_usd_total` и counters `vibe.*`. REST `GET /api/obs/metrics` (read-only, correlation ID из `X-Correlation-ID`) подхватывает автоматически: `metrics.vibe`. UI: VibeTab — панель «R-094 · vibe-метрики поверх OBS-01» (счётчики + 1st-iter + avg run + tokens/cost + correlation id). Тесты: `tests/test_obs_vibe_metrics.py`.

## Lane28 MODEL-MGMT (issue #158) — метрики `models.*` поверх OBS-01

- **R-095 manager**: события `models.manager.download` (done, size_gb, sha256-prefix), `models.manager.import`, `models.manager.cancel`, `models.manager.delete`, `models.manager.error` (warning); counters `models.manager.downloads` / `.imports` / `.cancels` / `.deletes`; gauge `models.manager.bytes_downloaded`. HF-токен НЕ в событиях (SEC-02: redaction полей + токен только в Authorization-заголовке).
- **R-097 bench**: событие `models.bench.run` (provider/model/fixture/ttft_sec/tps/tokens/ok); counter `models.bench.runs` (labels provider/model/ok); gauges `models.bench.ttft_sec.last`, `models.bench.tps.last`, `models.bench.tokens.last`.
- **R-098 advisor**: событие `models.advisor.recommend` (n_gpu_layers/mode); counter `models.advisor.recommendations`; gauge `models.advisor.n_gpu_layers.last`.
