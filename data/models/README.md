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
