# data/screen — runtime-данные экрана (lane4 SCREEN-CAP, R-046/R-047, issue #106)

В git лежат только этот README и `models.json` (каталог). Скриншоты, модели и journal — НЕ коммитятся (см. `.gitignore`: `data/screen/shots/`, `data/screen/models/`, `data/screen/journal.jsonl`, `data/screen/config.json`).

## Как класть модели (загрузка вручную, без автоскачивания)

- Vision (VLM) — через локальный Ollama (local-first, облако не используется): `ollama pull qwen2-vl-2b-instruct` (tier small, ~4 GB VRAM) или `ollama pull qwen2-vl-7b-instruct` (tier large, ~9 GB VRAM); альтернатива — `ollama pull llava-next-vicuna-7b-hf`. Каталог: `models.json → vision.tiers`. Ollama сам кладёт веса в свой кэш; `data/screen/models/vision/` — опционально для офлайн- Bachup-файлов.
- OCR — движки локальные: `tesseract` binary в PATH + `tessdata` (rus+eng), либо `pip install paddleocr` (веса кэшируются в `~/.paddleocr`, lazy import). Цепочка: tesseract → paddleocr (конфиг `ocr.engines`).

## Runtime-файлы (создаются автоматически)

- `config.json` — настройки capture/vision/ocr (VRAM-порог 0.85, языки OCR `rus+eng` и т.д.).
- `journal.jsonl` — append-only journal захватов/vision/OCR (redaction SEC-02, cap 5 МБ).
- `shots/` — кэш скриншотов `shot_<ts>.png` (retention MAX_SHOTS=20).

См. `docs/SCREEN.md` (архитектура, REST, метрики OBS) и `core/screen/`. В тестах модели не скачиваются — моки/fixtures (`tests/test_screen_*.py`).

## Runtime-файлы (lane18 SCREEN-UIA, issue #138, R-085/R-086)

- `uia_audit.json` — машинно-генерируемый отчёт аудита UIA (матрица «приложение → доступно», `POST /api/screen-auto/uia/audit/run`) — НЕ коммитится (.gitignore).
- `index/` — vision-индекс экрана (`latest.json` + `entries/entry_<ts>_<id>.json`, retention `index.max_entries`): скриншот → локальная VLM → контур (элементы с bbox/text/state); `POST /api/screen/index/refresh`, query `GET /api/screen/index/query` — НЕ коммитится (.gitignore).

## Runtime-файлы (lane23 SCREEN-GUARD, issue #148, R-088/R-089)

- `guardrails.json` — политика guardrails экранных действий (whitelist/blacklist приложений/оков, запрет injection в UAC/Credential UI/пароли, envelope STORAGE_CONTRACT, fail-closed; REST `GET/POST /api/screen-auto/guardrails*`) — НЕ коммитится (.gitignore). READ-режим `GET /api/screen/context` данные не пишет (только journal counts + OBS `screen.context.*`).
