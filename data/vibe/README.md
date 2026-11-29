# data/vibe — runtime-данные vibe-coding цикла (lane4 VIBE, issue #110, R-054..R-056)

В git лежит только этот README. Runtime-файлы создаются автоматически и НЕ коммитятся (см. `.gitignore`: `data/vibe/state.json`, `data/vibe/journal.jsonl`, `data/vibe/confirmations.json`, `data/vibe/checkpoints/`).

## Runtime-файлы

- `state.json` — STORAGE_CONTRACT §8.1 envelope `{owner: "core/vibe", schema_version: 1, data: {runs, counters}}`: checkpoint каждого vibe-run после каждого шага (kill -9 → `POST /api/vibe/runs/{id}/resume`). Atomic replace (tmp O_EXCL|O_NOFOLLOW → fsync → os.replace → fsync dir), fail closed на unknown schema_version (no downgrade).
- `journal.jsonl` — append-only journal событий (vibe.run/step/apply/confirm/feedback/resume/cancel), redaction (SEC-02), cap 5 МБ (ротация).
- `confirmations.json` — pending single-use confirmation tokens для CRITICAL apply (`core/plugins/confirmations.py`: TTL 15 мин, params-hash = run_id + patch_id + targets, replay → ошибка).
- `checkpoints/` — per-run checkpoint-файлы (lane7 LOOPS, issue #118, R-058): `<run_id>.json`, envelope `{owner, schema_version, data}` (STORAGE_CONTRACT §8.1), atomic replace (tmp O_EXCL|O_NOFOLLOW → fsync → os.replace → fsync dir), fail closed на unknown schema_version (no downgrade). Пишется после каждого шага vibe-цикла (`core/vibe/loop.py::_checkpoint`), читается при resume (`POST /api/vibe/runs/{id}/resume`, kill -9 → продолжение с последней контрольной точки). Вся директория — в `.gitignore`.
- `auto/` — runtime автономного цикла (lane9 AUTO, issue #124, R-064): `state.json`/`journal.jsonl`/`confirmations.json`/`checkpoints/` — в `.gitignore`, в git только `auto/README.md`. См. `docs/VIBE.md` §10.

Секреты — только OS credential store, никогда не попадают в state/journal (redaction).

См. `docs/VIBE.md` (архитектура, REST, метрики) и `core/vibe/` (`loop.py` VIBE-01, `orchestrator.py` VIBE-02, `healing.py` VIBE-03). В тестах модули НЕ скачивают ничего — моки/fixtures (`tests/test_vibe_*.py`).
