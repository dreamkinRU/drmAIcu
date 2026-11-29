# -*- coding: utf-8 -*-
"""core.models — lane28 MODEL-MGMT (issue #158, §9.1 волна 5): R-095 Local Model Manager + R-097 бенчмарки + R-098 VRAM-advisor.

- R-095 `manager.py` — скачивание GGUF через huggingface_hub (lazy-import, только по явному действию пользователя),
  прогресс + отмена, кэш `data/models/cache/`, удаление, импорт в Ollama (`/api/create`); состояние
  `data/models/manager.json` — envelope STORAGE_CONTRACT §8.1 (owner `core/models/manager`, schema_version=1,
  atomic write, fail closed на unknown schema). Новые модели регистрируются в `core/model_registry.py`
  (provider `llamacpp`, kind `local`, source `manager`, доп. поле `file`).
- R-097 `bench.py` — бенчмарки tok/s + TTFT на детерминированных fixtures (`data/models/bench/fixtures.json`,
  в git) против локальных серверов (Ollama /api/chat, OpenAI-compatible /v1/chat/completions, stream);
  история `data/models/bench/history.json` (envelope owner `core/models/bench`, gitignored), метрики OBS-01
  `models.bench.*`.
- R-098 `vram_advisor.py` — автоподбор n_gpu_layers под доступную VRAM и размер модели/контекст
  (эвристика веса + KV-cache + замер через `core.obs.sample_resources` + claims R-071); принцип OBS-01
  «unsupported ≠ 0»: без nvidia-smi advisor fail-open → `n_gpu_layers=-1` (все слои, llama.cpp), а не 0.

Безопасность: скачивание/импорт/запуск бенчмарка — только mutating REST под `check_local_browser_request(require_origin=True)`
(SEC-01, origin-guard); все URL — `guards.validate_url` (SSRF, redirect-hop валидация); HF-токен — только в
Authorization-заголовке запроса, НИКОГДА не в state/логи/события (SEC-02, redaction `core.obs._redact`).

Модули stdlib-only на import (huggingface_hub — lazy внутри функций).
"""
