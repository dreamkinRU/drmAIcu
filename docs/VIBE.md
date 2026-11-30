# Vibe-coding (VIBE) — lane4 Phase C: VIBE-01/02/03 (R-054..R-056, issue #110)

Vibe-цикл drmAIcu: голос/текст → понимание → skill match → генерация патча → preview + self-check (tsc/pytest на overlay) → подтверждение → apply через PATCHMASTER → self-check; плюс multi-model orchestration для длинных задач и self-healing при падении тестов.

Local-first: дефолт — локальные модели (Ollama/llama.cpp) с учётом контекстного окна и VRAM; облако — только резерв. Единственный путь записи в исходники — PATCHMASTER (`patch_engine.py`, вызывается только его API). Все внешние действия — через Capability Gateway (R-018); CRITICAL apply — с single-use confirmation token.

## 1. Архитектура (файлы)

- `core/vibe/__init__.py` — пути `data/vibe/`, state envelope (STORAGE_CONTRACT §8.1), journal (redaction, cap), confirmation manager.
- `core/vibe/loop.py` — `VibeLoop` (VIBE-01): run/resume/cancel/apply/feedback, checkpoint после каждого шага, метрики в `core/obs`.
- `core/vibe/checkpoint.py` — per-run checkpoint/resume (lane7 LOOPS, R-058, issue #118): `save_checkpoint(run_id, step, state)`, `load_checkpoint(run_id) -> dict | None`, `list_checkpoints()`; файлы `data/vibe/checkpoints/<run_id>.json` (в .gitignore), envelope STORAGE_CONTRACT §8.1, atomic write (fsync), fail closed на unknown schema_version.
- `core/vibe/orchestrator.py` — `Orchestrator` (VIBE-02): план → генерация несколькими моделями → self-check → judge (R-020) → merge.
- `core/vibe/healing.py` — `Healer` + `heal()` (VIBE-03): auto-retry с другой моделью/промптом, escalation после N подряд.
- `api/routes_vibe.py` — REST (один роутер в `ALL_ROUTERS`, `api/__init__.py`); mutating POST — под глобальным `local_origin_guard` (SEC-01, require_origin=True).
- `src/components/tabs/VibeTab.tsx` — таб «Vibe» (`TabId 'vibe'`, кнопка в `Header.tsx`, рендер в `App.tsx`).
- `data/vibe/` — runtime state (в git только README; state/journal/confirmations в `.gitignore`).
- `tests/test_vibe_{store,healing,orchestrator,loop,api}.py` — все внешние вызовы (LLM/gateway/PATCHMASTER/router) — моки.

## 2. VIBE-01 (R-054) — vibe-coding loop

Шаги run: `understand` → `skill_match` (детерминированный token-overlap по name/description/capabilities, ленивая подгрузка ТОЛЬКО релевантного skill в prompt) → `route` (`core/router/matrix.py::lookup(task) -> {model, provider, reason}`, lazy — параллельная lane; fallback local-first) → `generate` (LLM → JSON-патч с `operations`) → `preview` (`patch_engine.preview_patch`) → `self_check` (`patch_engine.test_apply` — tsc/pytest на overlay всех изменяемых файлов) → `done` (status `preview_ready`) → `apply` → `applied`.

- Preview обязателен всегда; apply — только явно (`apply: true` в запросе или `POST /api/vibe/runs/{id}/apply` из UI после review diff) — это и есть подтверждение.
- CRITICAL targets (`guards.is_critical_rel`: `main.py`, `src/`, `core/`, `docs/` и т.д.) → apply отклоняется с `confirmation_required`, пока не передан single-use token из `POST /api/vibe/runs/{id}/confirm` (TTL 15 мин, params-hash = run_id + patch_id + targets, replay → `confirmation_invalid`).
- Метрика: `vibe_first_iteration_success` = доля runs, завершившихся с первой попытки (цель Phase C ≥ 40%, Phase E ≥ 75%) — gauge в `core/obs` + `GET /api/vibe/metrics`.

## 3. VIBE-02 (R-055) — multi-model orchestration (длинные задачи)

`mode: "orchestrated"`: запрос декомпозируется на подзадачи (cap 4) → для каждой подзадачи кандидаты моделей (router lookup + fallback chain, дедуп, cap 3) генерируют патч → self-check каждого → judge выбирает победителя (prompt «ответь только #N», парсинг как AI-03/R-020; fallback — первый прошедший self-check) → operations победителей merg-ятся в один патч → обычный preview/self-check/apply. Без дублирования council AI-03; маршрутизация моделей — внутри одной задачи.

## 4. VIBE-03 (R-056) — self-healing

`heal(step, route, healer)`: при фейле self-check/preview/invalid-JSON — auto-retry до `max_iterations` с ротацией модели (alternate models из fallback chain) и feedback об ошибке в prompt_suffix; сигналы: `self_check_failed`, `tool_call_invalid` (×2 подряд → `tool_call_invalid_x2`), `user_thumbs_down` (`POST /api/vibe/runs/{id}/feedback`). После `max_retries` подряд фейлов — escalation (status `escalated`, событие `vibe.escalate` в obs/journal) БЕЗ бесконечных ретраев и без запросов пользователю.

## 5. Checkpoint/resume (kill -9 → resume)

`data/vibe/state.json` — envelope `{owner: "core/vibe", schema_version: 1, data: {runs, counters}}`, atomic replace, fail closed на unknown schema_version. Checkpoint пишется после каждого шага (`vibe.step` в journal). После kill -9: `POST /api/vibe/runs/{run_id}/resume` — догенерация с последнего checkpoint (attempts сохранены).

R-058 (lane7 LOOPS, issue #118): дополнительно per-run checkpoint-файлы `data/vibe/checkpoints/<run_id>.json` (`core/vibe/checkpoint.py`) — пишутся после каждого шага (`loop.py::_checkpoint`, вместе со state.json), atomic write (tmp O_EXCL|O_NOFOLLOW → fsync → os.replace → fsync dir), envelope `{owner, schema_version, data}`, fail closed на unknown schema_version (no downgrade, write-guard). `resume()` читает последний checkpoint с диска: если run выпал из state.json, он восстанавливается из checkpoint; продолжение — с последней контрольной точки (attempts сохранены), не с начала. CRITICAL apply при resume требует свежий single-use token (`confirmation_token` в теле POST).

## 6. REST API (`api/routes_vibe.py`)

| Метод | Endpoint | Назначение |
|---|---|---|
| GET | `/api/vibe` , `/api/vibe/status` | статус: runs_total, active, метрики (read-only) |
| GET | `/api/vibe/runs` | список runs (read-only) |
| GET | `/api/vibe/runs/{run_id}` | run + journal run + checkpoint (read-only) |
| GET | `/api/vibe/journal` | append-only journal (read-only) |
| GET | `/api/vibe/metrics` | counters + `vibe_first_iteration_success_rate` (read-only) |
| GET | `/api/vibe/checkpoints` | per-run checkpoints (read-only, R-058) |
| POST | `/api/vibe/run` | `{request, mode: single|orchestrated, apply, max_iterations, confirmation_token?}` — запуск цикла |
| POST | `/api/vibe/runs/{id}/resume` | resume из checkpoint (kill -9 → последняя контрольная точка); опц. `confirmation_token` для CRITICAL apply |
| POST | `/api/vibe/runs/{id}/cancel` | cancel |
| POST | `/api/vibe/runs/{id}/apply` | apply через PATCHMASTER; CRITICAL → `confirmation_token` обязателен |
| POST | `/api/vibe/runs/{id}/confirm` | выдать single-use token для CRITICAL apply |
| POST | `/api/vibe/runs/{id}/feedback` | `{verdict: thumbs_down|ok, note?}` — thumbs_down → self-heal |

Формат ответов единый: `{'success': True, ...}` / `{'success': False, 'error', 'code'}`. Mutating POST — под `local_origin_guard` (Origin loopback обязателен, Host loopback, Sec-Fetch-Site ≠ cross-site, клиент loopback) + audit в LOG с redaction.

## 7. Безопасность

- PATCHMASTER — единственный путь записи в исходники; vibe-цикл вызывает только `preview_patch`/`test_apply`/`apply_patch` (никаких прямых записей файлов). Stale preview отклоняется (snapshot_id/expected_sha), multi-file — через snapshot + journal PATCH-02.
- CRITICAL apply — только со single-use confirmation token (TTL 15 мин, params-hash), replay → `confirmation_invalid`; токен не логируется (redaction).
- Все capability-действия — через Capability Gateway R-018 (`VibeLoop.exec_action` → `engine.execute_capability`, WRITE/CRITICAL — со confirmation token gateway).
- Секреты — только OS credential store; journal/state — с redaction (SEC-02), symlink/reparse отклоняются (FILE-01).
- Skills — только чтение инструкций (markdown-first, ADR-11), никакого выполнения skill-кода.

## 8. UI

Таб «Vibe» (`VibeTab.tsx`): поле задачи + mode (single/orchestrated) + max iterations + флаг apply; список runs со статусами (running/preview_ready/applied/failed/escalated/cancelled), skill/route/attempts; детали run (patch operations, preview/self-check, journal); кнопки Apply (для CRITICAL — confirm → token → apply), Resume, Cancel, 👎 self-heal; метрика 1st-iteration success vs цель 40%. Poll 10 с.

## 9. Тесты

`tests/test_vibe_store.py` (envelope fail-closed, journal redaction, single-use tokens), `test_vibe_healing.py` (сигналы, escalation, ротация), `test_vibe_orchestrator.py` (extract patch JSON, план, judge #N, merge), `test_vibe_loop.py` (полный цикл, checkpoint/resume kill -9, CRITICAL confirmation, thumbs_down heal), `test_vibe_api.py` (e2e REST: read-only, origin-guard 403 без Origin, run→apply flow). Все внешние вызовы — моки, без скачиваний и без реальных LLM.
`tests/test_vibe_checkpoint.py` (lane7, issue #118, R-058): kill -9 → resume (эмуляция падения: checkpoint на диске → новый «процесс» → resume, в т.ч. с потерянным state.json), checkpoint после каждого шага, atomic write (fsync, tmp не остаётся), envelope fail closed на unknown schema_version, path traversal в run_id, CRITICAL resume со свежим token, e2e REST `/api/vibe/checkpoints` + `/runs/{id}/resume`.

## 10. AUTO-01 (R-064, lane9, issue #124) — автономный долгий цикл (задача → план → шаги → self-check → продолжение)

`core/vibe/auto.py` — `AutoLoop` поверх VIBE-01/02/03 + council (R-057) + checkpoint (R-058). Цикл: `plan` (LLM-планировщик → JSON-массив подзадач, cap 10; deterministic fallback — разрезка по предложениям) → для каждого шага `execute` (это обычный `VibeLoop.run`: generate → preview → self-check → [apply]) → при упавшем/спорном шаге опционально `council` (R-057 `run_council`, только вызов, read-only) → checkpoint после каждого шага → продолжение со следующим шагом.

- **Kill-switch**: `stop(cycle_id)` / `kill_all()` — persisted флаг в state + in-memory event; исполняющий поток останавливается между шагами (in-flight шаг доигрывает), статус `killed`, journal `vibe.auto.kill`/`vibe.auto.kill_all`. Новый `start` снимает глобальный kill-switch.
- **Лимиты**: `max_tasks` (шагов за цикл, cap 20), `max_hours` (время цикла, cap 24), `max_tasks_per_hour` (rate limit, cap 120) — при превышении до старта шага статус `limit_reached` + journal `vibe.auto.limit`, цикл останавливается.
- **Метрики**: `auto_loop_tasks_per_hour` — gauge `core/obs` + `GET /api/vibe/auto/metrics`; counters `auto_loop.*` (cycles/tasks/council_calls/confirmations_required/killed/limit).
- **CRITICAL-шаги — только через confirmation UI**: single-use token (TTL 15 мин, params-hash — семантика Capability Gateway R-018, `core/vibe.confirmation_manager`). Без валидного токена CRITICAL apply НЕ выполняется (fail closed): цикл встает в `awaiting_confirmation`, `resume(cycle_id, confirmation_token=...)` применяет шаг (`VibeLoop.apply_run` с token) и продолжает цикл; невалидный token → `confirmation_invalid`, шаг не применяется.
- **Checkpoint/resume (kill -9)**: state `data/vibe/auto/state.json` + per-cycle checkpoint `data/vibe/auto/checkpoints/<cycle_id>.json` (R-058 primitives, envelope §8.1, atomic write, fail closed) пишутся после каждого шага; `resume` читает последний checkpoint с диска (даже если run evict-нут из state) и продолжает цикл с последней контрольной точки, а не с начала.
- **Persistence**: `data/vibe/auto/` (state/journal/confirmations/checkpoints — в `.gitignore`, в git только README), journal событий `vibe.auto.*` с redaction SEC-02.

REST (`api/routes_vibe.py`, все mutating POST — под глобальным `local_origin_guard` SEC-01):

| Метод | Endpoint | Назначение |
|---|---|---|
| GET | `/api/vibe/auto` , `/api/vibe/auto/metrics` | status + метрики incl. `auto_loop_tasks_per_hour` (read-only) |
| GET | `/api/vibe/auto/cycles` , `/api/vibe/auto/cycles/{id}` | список циклов; цикл + journal + checkpoint (read-only) |
| GET | `/api/vibe/auto/journal` | journal `vibe.auto.*` (read-only) |
| POST | `/api/vibe/auto/start` | `{task, mode, apply, council, max_tasks, max_hours, max_tasks_per_hour, background, confirmation_token?}` |
| POST | `/api/vibe/auto/{cycle_id}/stop` | kill-switch цикла |
| POST | `/api/vibe/auto/{cycle_id}/resume` | resume после kill -9; опц. `confirmation_token` для CRITICAL-шага |
| POST | `/api/vibe/auto/kill` | глобальный kill-switch |

UI: секция «AUTO (R-064)» в `VibeTab.tsx` — задача, лимиты (max tasks/hours/tasks-h), apply/council, запуск (background), список циклов со статусами, Stop (kill-switch), Resume, Kill all, чип `tasks/h`.

Тесты: `tests/test_vibe_auto.py` (15): план (parse/fallback), полный цикл done + метрики + journal + checkpoint, kill-switch между шагами, kill_all, лимиты max_tasks/max_hours/max_tasks_per_hour + окно часа метрики, CRITICAL без токена не выполняется → resume с token применяет (невалидный → confirmation_invalid), kill -9 (KeyboardInterrupt) → новый «процесс» → resume продолжает цикл с последней точки, council retry/abort, e2e REST (read-only, origin-guard 403 без Origin, start/stop/resume/kill). Все вызовы — моки/deterministic fixtures, без реальных LLM.

## 11. SELF-CHECK (R-092, lane26, issue #156) — патч → тесты в песочнице → verdict → PATCHMASTER

`core/vibe/selfcheck.py` (`SelfCheck.run(patch)`): preview (read-only) → `git worktree add --detach` копия HEAD → применение патча в копии (worker `python -m core.vibe.selfcheck --worker`) → целевые `pytest` (эвристика по target_files + smoke `test_vibe_loop`/`test_sandbox_core`) и `typecheck` если менялся фронт — всё в песочнице `core/sandbox` (no network, policy read-only). Verdict `pass/fail` + `reasons`; **fail-closed**: self-check не запущен/упал → патч НЕ применяется, только journal. Лимиты: `max_duration_sec=600`. Метрики R-094: `obs vibe.selfcheck.*`.

Хук: `get_vibe_loop()` создаёт `VibeLoop(self_check=_default_self_check)`; прямой `VibeLoop()` без `self_check` — обратная совместимость (старый `_test_apply`). REST: read-only `GET /api/vibe/selfcheck/status`, mutating `POST /api/vibe/selfcheck/run` {run_id | patch} (origin-guard). UI: VibeTab — кнопка «Self-check (песочница)» у run + чип последнего verdict. Тесты: `tests/test_vibe_selfcheck.py` (10, инъекции worktree_factory/launcher).

## 12. PIPELINE (R-111, lane36, issue #178) — варианты → self-check → судья

`Orchestrator.run()`: каждый кандидат от своей модели проходит self-check (R-092, verdict dict с reasons попадает в report и в judge-listing), judge (AI-03) выбирает среди **прошедших** self-check; если никто не прошёл — fail-closed `no_winner`. REST: mutating `POST /api/vibe/pipeline/run` (origin-guard) — возвращает patch, но **не применяет** (дальше PATCHMASTER с confirm). UI: VibeTab режим `pipeline`. Тесты: `tests/test_vibe_pipeline.py` (5, моки llm/judge/self_check).

## Домен AUTONOMY (R-126 + R-136) — волна 8 (lane46, issue #194)

Read-only статус автономии: `core/vibe/autonomy.py` (`autonomy_status()`) + `GET /api/vibe/autonomy/status`. Реестр autonomous runs поверх `core/vibe/auto.py` (что делал/какие capabilities/лимиты max_tasks/max_hours/max_tasks_per_hour/kill-switch/journal), сводка сценариев по mode (R-136), security-политика (R-147), pending confirmations (redacted), метрики `auto_loop.*` из OBS-01, target `auto_loop_tasks_per_hour_max`. UI: панель в AutoTab. Тесты: `tests/test_lane46_autonomy_sec.py`.
