# data/bench — набор задач TASK-BENCH (lane53, R-173, issue #202, WAVE-9 §9.4)

В git лежат только этот README и `tasks.json` (20 file-based задач, versioned, `schema_version: 1`, owner `core/vibe/bench`). Runtime-данных bench в репо нет: отчёт — in-memory + stdout CLI, запись в репозиторий отсутствует.

## Запуск

- `python -m core.vibe.bench` — read-only dry-run: валидация `data/bench/tasks.json` и план, без worktree.
- `python -m core.vibe.bench --run` — полный прогон: per-task временный git worktree HEAD (паттерн selfcheck R-092), vibe pipeline (R-111) с local-only router (no-cloud), патч применяется внутри worktree worker'ом, self-check verdict (targeted pytest + expect), cleanup в finally. No network; `git status --porcelain` сверяется до/после (`repo_writes_outside_worktree = 0`).

## Метрики (OBS-01, R-143)

`bench.task.*` per-task (run/pass/fail + duration), `bench.runs`/`bench.passed`/`bench.failed`, gauge `bench.success_rate`; алерт `bench.alert` (critical) при `success_rate < 0.9`. См. `core/vibe/bench.py` и `tests/test_lane53_task_bench.py`.
