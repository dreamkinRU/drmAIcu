# Vibe-coding (VIBE) — lane4 Phase C: VIBE-01/02/03 (R-054..R-056, issue #110)

Vibe-цикл drmAIcu: голос/текст → понимание → skill match → генерация патча → preview + self-check (tsc/pytest на overlay) → подтверждение → apply через PATCHMASTER → self-check; плюс multi-model orchestration для длинных задач и self-healing при падении тестов.

Local-first: дефолт — локальные модели (Ollama/llama.cpp) с учётом контекстного окна и VRAM; облако — только резерв. Единственный путь записи в исходники — PATCHMASTER (`patch_engine.py`, вызывается только его API). Все внешние действия — через Capability Gateway (R-018); CRITICAL apply — с single-use confirmation token.

## 1. Архитектура (файлы)

- `core/vibe/__init__.py` — пути `data/vibe/`, state envelope (STORAGE_CONTRACT §8.1), journal (redaction, cap), confirmation manager.
- `core/vibe/loop.py` — `VibeLoop` (VIBE-01): run/resume/cancel/apply/feedback, checkpoint после каждого шага, метрики в `core/obs`.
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

## 6. REST API (`api/routes_vibe.py`)

| Метод | Endpoint | Назначение |
|---|---|---|
| GET | `/api/vibe` , `/api/vibe/status` | статус: runs_total, active, метрики (read-only) |
| GET | `/api/vibe/runs` | список runs (read-only) |
| GET | `/api/vibe/runs/{run_id}` | run + journal run (read-only) |
| GET | `/api/vibe/journal` | append-only journal (read-only) |
| GET | `/api/vibe/metrics` | counters + `vibe_first_iteration_success_rate` (read-only) |
| POST | `/api/vibe/run` | `{request, mode: single|orchestrated, apply, max_iterations, confirmation_token?}` — запуск цикла |
| POST | `/api/vibe/runs/{id}/resume` | resume с checkpoint |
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
