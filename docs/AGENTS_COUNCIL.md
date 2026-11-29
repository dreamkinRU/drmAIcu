# AGENTS_COUNCIL — Lane6 COUNCIL (Phase D, issue #117): R-057 (AGENT-01) + R-059 (AGENT-03)

Multi-agent council поверх AI-03 (R-020) + Event Bus для inter-agent messaging. Local-first: council-раунды на small локальной модели, финальный вердикт judge — на large; cloud — только как fallback по ADR-12 (переключение local→cloud только при quota 429).

## 1. Состав

- `core/agents/events.py` — R-059: `EventBus`.
- `core/agents/council.py` — R-057: `run_council(task, agents, judge_model=None) -> {verdict, votes, provenance}` и `stream_council(...)` (async generator SSE-событий); lane7 konsumит `run_council`.
- `core/agents/provenance.py` — sha256 промпта/вердикта, sanitized agent-ref, vote/provenance builders.
- `api/routes_agents.py` — расширение существующего роутера (AI-03): `POST /api/agents/council` (SSE), `GET /api/agents/events`, `GET /api/agents/events/stream`.
- `src/components/tabs/AgentsTab.tsx` — расширение панели AI-03: Council Phase D + Event Bus trace + раунды/голоса в RunsPanel.
- `data/agents/` — runtime (в git только `README.md`; `events.jsonl`/`*.tmp` — в `.gitignore`).
- `tests/test_agents_{events,council,api,ui}.py` — моки LLM / deterministic fixtures, EventBus на tmp_path; реальные модели в тестах не вызываются.

## 2. Event Bus (R-059, `core/agents/events.py`)

Перечисленные события (allowlist, unknown → `ValueError`): `plan.created, step.started, tool.call, tool.result, file.diff, screen.snapshot, router.switch, quota.warning, confirm.request, error, done` — плюс расширение Lane6: `council.start, council.round, council.vote, council.verdict`.

- `bus.emit(event, payload=None, correlation_id=None, level='info') -> record {seq, ts, event, level, correlation_id, payload}` — redaction SEC-02 (secret-ключи → `***`, строки через `api.shared.redact_text` lazy), затем: ring buffer (retention max 1000 событий / 6 ч) + append-only JSONL `data/agents/events.jsonl` (cap 5 МБ → ротация хвоста 500 строк; symlink/reparse → запись пропускается; fsync; запись best-effort — не роняет emit) + эмит в `core/obs` (read-only: kind `agent.event`, counter `agents.event`, correlation IDs OBS-01) + dispatch подписчикам.
- `bus.subscribe(pattern, callback) -> sub_id` — pattern: точное событие | `prefix.*` | `*`; `bus.unsubscribe(sub_id)`.
- `bus.query(limit, event, correlation_id)` — live ring buffer (read-only); `bus.journal_read(limit, event, correlation_id)` — JSONL; `bus.stats()`.
- Singleton: `get_bus()` / `set_bus()` / `reset_bus(path)` + module-level `emit/query/journal_read/subscribe`.

## 3. Council (R-057, `core/agents/council.py`)

`run_council(task, agents, judge_model=None, *, rounds=2, query_fn, bus=None, router_lookup=None, task_kind='reasoning', timeout=120.0, on_event=None) -> {verdict, winner_index, winner_name, votes, provenance}`

Схема: `plan.created` → N раундов спора (каждый агент отвечает; со 2-го раунда видит ответы других, контекст ограничен) → голосование (`Вариант #N`) → judge выносит итоговый вердикт → `done`. Все события дублируются в Event Bus (`step.started`, `council.round`, `council.vote`, `council.verdict`, `error`, `done`).

- Council-раунды и голосование — на small локальной модели, выбранной через `core/router` matrix `lookup({'kind', 'context_tokens'})` (read-only; fallback — `ollama/qwen2.5-coder:1.5b`). Kept read-only: matrix/quota файлы не меняются.
- Финальный вердикт judge — на large: `judge_model` = `None` (default large) | `'provider/model'` | dict. В REST default — `agent_engine._get_judge_model()` (cloud large → fallback local large); ADR-12: cloud только при quota 429.
- `query_fn(candidate, messages, timeout) -> str` — инъекция LLM (в API — `agent_engine._query_model`; в тестах — мок). Без `query_fn` — `ValueError`.
- `provenance`: `{mode: 'council', council: 'phase-d', prompt_sha256, verdict_sha256, criteria, agents[{name,provider,model,ok}], rounds[{round,provider,model,reason,answers}], votes[{voter,choice_index,choice_name}], judge, winner_index, router}` — кто что предложил и какой вердикт; полный текст задачи в journal не пишется (только sha256).
- `stream_council(...)` — SSE-события: `status, round_start, agent_done, round, vote, judge_verdict, meta (provenance + метрики), done/error`.

## 4. REST (в `api/routes_agents.py`, mutating — под origin-guard SEC-01 через middleware в main.py)

- `POST /api/agents/council` — SSE-стрим council (body: `{task, agents[], judge_model?, rounds?}`); `meta`-событие записывается в историю запусков (`_record_run('council', ..., provenance)`) → виден в `GET /api/agents/runs`.
- `GET /api/agents/events?limit=&event=&correlation_id=` — read-only: `{events (ring), journal (JSONL), stats}`.
- `GET /api/agents/events/stream?limit=&event=&max_events=&max_wait_sec=` — SSE live trace: replay ring-хвоста, затем live; close после `max_events` (0 — до disconnect / `max_wait_sec`).

Существующий AI-03 `POST /api/task/council` не изменён.

## 5. UI (`src/components/tabs/AgentsTab.tsx`)

Поверх AI-03: панель «Council Phase D» (задача + число раундов → `POST /api/agents/council`, SSE через fetch-reader: статусы, голоса, вердикт судьи, provenance) и панель «Event Bus — live trace» (`GET /api/agents/events`, polling 8 с). В RunsPanel для `provenance.council === 'phase-d'` показываются council-раунды (модель раунда) и голоса.

## 6. Безопасность и хранение

- Mutating endpoints — только через origin-guard (SEC-01) + confirmation для CRITICAL через Capability Gateway (R-018); council вызывает только LLM (локальные модели + fallback по ADR-12).
- SSRF: `guards.validate_url` на всех внешних URL; секреты — только env/OS credential store, в journal/логах — redaction SEC-02.
- `data/agents/events.jsonl` — runtime, в `.gitignore`; в git — только `data/agents/README.md`.
- VRAM-бюджет — через Resource Governor (PLUG-01); council не раздувает системные промпты (хранит sha256, а не тексты).

## 7. Проверка

`python -m pytest tests/test_agents_events.py tests/test_agents_council.py tests/test_agents_api.py tests/test_agents_ui.py -q`, полный `python -m pytest tests -q`, `npm run typecheck`, `npm run build`.
