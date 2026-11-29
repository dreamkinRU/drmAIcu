# data/models — модельный реестр (lane17 LOCAL-CORE, R-072 / LOC-05, issue #137)

В git лежит только этот README. Runtime-файлы — в `.gitignore`:

- `registry.json` — реестр моделей (`core/model_registry.py`): размер (`size_gb`), квантование (`quant`),
  последнее использование (`last_used_at` / `usage_count` / `total_tokens`), назначение
  (`purposes`: chat/vision/stt/tts/code). STORAGE_CONTRACT §8.1 envelope
  `{owner: "core/model_registry", schema_version: 1, data}`, запись только через `guards.atomic_write_json`,
  чтение fail-closed (`guards.load_json_storage`, unknown schema_version — без downgrade и без перезаписи).
- `*.tmp` — временные файлы atomicio.

Заполняется автоматически: probe локальных серверов (`POST /api/providers/probe`) и каждый запуск модели
(`agent_engine._record_run` → `ModelRegistry.touch`). Ручное редактирование — ModelsTab (UI-редактор реестра)
или `POST /api/models/registry/upsert`. Фундамент для §8.4/§8.5 (voice/screen потребляют этот реестр).
Секретов здесь нет (SEC-02).

## lane28 MODEL-MGMT (issue #158, §9.1): R-095 Local Model Manager + R-097 bench + R-098 VRAM-advisor

В git лежат только этот README и детерминированные fixtures. Runtime-файлы — в `.gitignore`:

- `cache/` — скачанные GGUF-файлы (`core/models/manager.py`, layout `<repo_id>/<filename>`, partial — `*.tmp`);
- `manager.json` — envelope STORAGE_CONTRACT §8.1 (owner `core/models/manager`, schema_version=1, atomic write, fail closed на unknown schema): jobs (прогресс/отмена/ошибка) + index файлов кэша;
- `bench/fixtures.json` — **в git**: детерминированные бенч-fixture'ы (temperature=0) для R-097;
- `bench/history.json` — envelope (owner `core/models/bench`, schema_version=1, cap 200): история tok/s/TTFT.

Скачивание — только по явному mutating-действию (`POST /api/models/manager/download`, origin-guard SEC-01). HF-токен — только в Authorization-заголовке запроса, никогда не в state/логи (SEC-02). Новые GGUF регистрируются в `registry.json` под provider `llamacpp` (kind `local`, source `manager`, поле `file` = {path, sha256, repo_id, revision, backend}).
