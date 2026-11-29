# data/vibe/auto — runtime автономного цикла (lane9 AUTO, issue #124, R-064 AUTO-01)

В git лежит только этот README. Runtime-файлы создаются автоматически и НЕ коммитятся (см. `.gitignore`: `data/vibe/auto/state.json`, `journal.jsonl`, `confirmations.json`, `checkpoints/`, `*.tmp`).

## Runtime-файлы

- `state.json` — STORAGE_CONTRACT §8.1 envelope `{owner: "core/vibe", schema_version: 1, data: {cycles, task_starts, global_kill, counters}}` (envelope как у `data/vibe/state.json`): checkpoint после каждого шага цикла, atomic replace (tmp O_EXCL|O_NOFOLLOW → fsync → os.replace → fsync dir), fail closed на unknown schema_version (no downgrade).
- `journal.jsonl` — append-only journal событий автономного цикла (`vibe.auto.start/plan/task/step/council/confirmation_required/resume/kill/kill_all/limit/done/failed`, redaction SEC-02, cap 5 МБ с ротацией).
- `checkpoints/` — per-cycle checkpoint `<cycle_id>.json` (R-058, `core/vibe/checkpoint.py`): пишется после каждого шага → kill -9 → `POST /api/vibe/auto/{cycle_id}/resume` продолжает цикл с последней контрольной точки, а не с начала.
- `confirmations.json` — pending single-use confirmation tokens для CRITICAL-шагов (`core/plugins/confirmations.py`: TTL 15 мин, params-hash, replay → ошибка; семантика Capability Gateway R-018). CRITICAL-шаг без валидного токена не выполняется.

Метрика `auto_loop_tasks_per_hour` — gauge в `core/obs` + `GET /api/vibe/auto/metrics`; лимиты `max_tasks` / `max_hours` / `max_tasks_per_hour` останавливают цикл (статус `limit_reached`); kill-switch (`POST /api/vibe/auto/{id}/stop`, `POST /api/vibe/auto/kill`) → статус `killed`.

См. `docs/VIBE.md` §10 (AUTO), `core/vibe/auto.py`, `tests/test_vibe_auto.py` (моки LLM, без реальных моделей).
