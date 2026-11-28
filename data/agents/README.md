# data/agents — runtime-данные Event Bus / council (lane6 COUNCIL Phase D, issue #117, R-057/R-059)

В git лежит только этот README. Runtime-файлы — НЕ коммитим (см. `.gitignore`):

- `events.jsonl` — append-only JSONL-журнал Event Bus (`core/agents/events.py`): все перечисленные
  события `plan.created, step.started, tool.call, tool.result, file.diff, screen.snapshot, router.switch,
  quota.warning, confirm.request, error, done` + `council.*` (R-057). Каждая строка: `{seq, ts, event, level,
  correlation_id, payload}` с redaction SEC-02 (secret-ключи -> `***`). Cap по размеру (5 МБ, ротация —
  хвост 500 строк), запись best-effort (ошибка записи не роняет emit), symlink/reparse-point -> пропуск.
- `*.tmp` — временные файлы ротации.

In-memory ring buffer с retention (max 1000 событий / 6 ч) — в `core/agents/events.py` (`EventBus`),
эмит событий в `core/obs` (read-only, kind `agent.event`, counter `agents.event`) с correlation IDs (OBS-01).

Live trace: `GET /api/agents/events` (ring + journal + stats, read-only) и `GET /api/agents/events/stream`
(SSE). Council (R-057): `POST /api/agents/council` (SSE) — раунды на small локальной модели через
`core/router` lookup (read-only), вердикт judge на large; journal council-раундов — те же `events.jsonl`
(`council.start/round/vote/verdict`). См. `docs/AGENTS_COUNCIL.md`.

В тестах runtime НЕ используется — EventBus с `path=tmp_path` (моки LLM, deterministic fixtures).
