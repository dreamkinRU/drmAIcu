# Screen — захват экрана + локальная vision + OCR (lane4 SCREEN-CAP, Phase C, R-046/R-047, issue #106)

Local-first, VRAM-aware: capture экрана (mss → PIL.ImageGrab → pyautogui, кэш скриншотов), структурное описание UI локальной VLM (Qwen2-VL tiers small/large, альтернатива LLaVA-NeXT) через локальный Ollama, OCR «тяжёлых» UI по цепочке Tesseract → PaddleOCR. Облако — НЕТ (ADR-13: vision/OCR только локально). Все тяжёлые зависимости грузятся лениво (lazy import), поэтому `core/screen/**` импортируется stdlib-only, а в тестах используются моки/fixtures без скачивания моделей.

## Состав (свои файлы lane4)

- `core/screen/__init__.py` — пути `data/screen/**` (config/journal/каталог/модели), `DEFAULT_CONFIG` (capture/vision/ocr, VRAM-порог 0.85), journal append-only с redaction (SEC-02) и cap 5 МБ, каталог `models.json` + `installed_models()`, `ollama_base_url()` из `settings.json`.
- `core/screen/capture.py` — R-046: `capture(monitor: int = 0) -> {"png": bytes, "width": int, "height": int, "at": str}` (+ monitor/backend/bytes/cache_path); stdlib-PNG энкодер (zlib, BGRA→RGB), backend-цепочка mss → pillow → pyautogui, кэш `data/screen/shots/shot_<ts>.png` с retention MAX_SHOTS=20, `CaptureUnavailable` при headless/нет backend'ов.
- `core/screen/vision.py` — R-046: `describe(image_png, prompt, model=None) -> {"text", "elements", "model", "vram_mb"}`; VLM tiers small (qwen2-vl-2b-instruct, ~4 GB VRAM) / large (qwen2-vl-7b-instruct, ~9 GB), VRAM-aware `pick_tier` (usage ≥ 0.85 → small), eviction + выгрузка (`keep_alive=0`) при высокой загрузке VRAM, ленивый ответ-парсинг `parse_elements` (JSON-блок → элементы с bbox 0..1), vram_mb = -1 при неподдерживаемом VRAM-мониторинге («unsupported ≠ 0»).
- `core/screen/ocr.py` — R-047: `ocr(image_png) -> {"text", "engine", "boxes"}`; цепочка движков из конфига: tesseract CLI (`-l rus+eng`, TSV → боксы {text, conf, left, top, width, height, line}) → PaddleOCR (lazy), `cer()` для приёмки точности на RU/EN, `OcrUnavailable` если все движки недоступны.
- `api/routes_screen.py` — REST (ниже); регистрация — одна строка в `api/__init__.py` (`ALL_ROUTERS`).
- `src/components/tabs/ScreenTab.tsx` + `TabId 'screen'` в `src/types/index.ts` + таб в `src/App.tsx` + кнопка «Экран» в `src/components/layout/Header.tsx` + typed-контракты `Screen*Response`.
- `data/screen/README.md` + `data/screen/models.json` — каталог (что класть и куда); скриншоты/модели/journal/config — в `.gitignore`, НЕ коммитятся.
- `tests/test_screen_capture.py`, `test_screen_vision.py`, `test_screen_ocr.py`, `test_screen_api.py` — моки/fixtures (shot_factory, http_post/http_get, runner/paddle_factory), e2e REST в slim-окружении (FastAPI-app без nicegui, как `tests/test_e2e_api.py`), без скачивания моделей.

## REST (api/routes_screen.py)

Read-only: `GET /api/screen/status` (backends-probe без захвата/загрузки моделей, конфиг redacted, ресурсы RAM/VRAM из OBS-01, vision tiers, OCR engines), `GET /api/screen/models` (каталог + installed), `GET /api/screen/metrics?limit=` (screen.* counters/gauges, события, ресурсы, targets: `vram_budget_utilization_max = 0.85`, `ocr_cer_max_ru_en = 0.10`), `GET /api/screen/journal?limit=`, `GET /api/screen/shots` (метаданные кэша), `GET /api/screen/shot` (последний скриншот, `image/png`, 404 если кэш пуст).

Mutating (POST, guard: глобальный `local_origin_guard` в main.py + локальная проверка как в routes_system): `POST /api/screen/capture` {monitor?, cache?} → мета + `png_b64`; `POST /api/screen/describe` {prompt, model?, png_b64?, monitor?} → text/elements/model/vram_mb (+ shot; без png_b64 — свежий скриншот); `POST /api/screen/ocr` {png_b64?, langs?, engine?, monitor?} → text/engine/boxes.

Все ответы — `JSONResponse({'success': ...})`, correlation ID из `X-Correlation-ID` (OBS-01); ошибки: 400 (empty_prompt/invalid_base64), 503 (capture_unavailable/vision_unavailable/ocr_unavailable), 403 от origin-guard.

## Модели и загрузка (без автоскачивания, вручную)

Каталог — `data/screen/models.json`: vision tiers small/large (Qwen2-VL-2B/7B, Ollama-names) + альтернатива llava-next-vicuna-7b-hf; OCR engines tesseract (binary + tessdata rus/eng) и paddleocr (lazy wheel). Загрузка: `ollama pull qwen2-vl-2b-instruct` / `qwen2-vl-7b-instruct` (или llava-альтернатива), tesseract в PATH, `pip install paddleocr` — см. `data/screen/README.md`. Модель грузится лениво при первом `describe` (Ollama держит в VRAM), после прогона — выгрузка `keep_alive=0` (конфиг `vision.unload_after_run`).

## Метрики (OBS-01, core/obs.py)

Counters: `screen.capture.runs` (backend), `screen.vision.runs` (model/tier), `screen.ocr.runs` (engine). Gauges: `screen.capture.last_ms` / `.last_bytes`, `screen.vision.last_ms` / `.vram_mb.last` / `.elements.last`, `screen.vram.utilization` (доля занятой VRAM, цель < 85% sustained — приёмка R-046), `screen.ocr.last_ms` / `.chars.last`. Ресурсы RAM/VRAM — `obs.sample_resources()` с принципом «unsupported ≠ 0» (null, не 0.0). Все события проходят redaction и несут correlation_id.

## Безопасность

Captrue/describe/ocr — локальные операции чтения экрана, но mutating `/api/screen/*` защищены loopback+Origin guard (require_origin, SEC-01/R-014). Никаких внешних URL: vision идёт только в локальный Ollama (`ollama_base_url` из settings.json/env), облако не используется. Журнал — redacted. PATCHMASTER и чужие роутеры не тронуты.

## UI

Вкладка «🖥 Экран» (Header → `screen`): статус backends + RAM/VRAM, кнопки «Скриншот» / «Описать (VLM)» (prompt + выбор модели/tier) / «OCR», просмотр скриншота, результат vision (текст + элементы с bbox), результат OCR (текст + боксы), метрики screen.* с targets, таблица моделей (installed), journal.

## Vision-индекс экрана (lane18 SCREEN-UIA, R-086 / SCR-02, issue #138)

Vision-контур + постоянная индексация экрана: скриншот (`capture`) → локальная VLM (`vision.describe`, CONTOUR_PROMPT: summary/active_window/elements с bbox 0..1 + text/state/notable_states) → нормализация (bbox_abs в px) → `data/screen/index/latest.json` + `entries/entry_<ts>_<id>.json` (atomic write, retention `index.max_entries`=50, redaction SEC-02, .gitignore). Query: нормализованный поиск по latest + истории (`index.history_scan`=5), score ≥ 0.5 (`gate.element_score` + text/state).

- `core/screen/index.py` — `ScreenIndexer.refresh()/latest()/entries()/query()/status()`; module-level `refresh()/status()/latest()/query()` + `get_indexer()/reset_indexer()`. VRAM-aware: refresh под lock, снапшоты `vram_usage` (obs) + router matrix **read-only** (`guards.load_json_storage` на `data/router/matrix.json`, без записей — никаких get_matrix/register), tier — через `vision.pick_tier`.
- REST `api/routes_screen.py`: read-only `GET /api/screen/index/status`, `GET /api/screen/index/latest` (404 `index_empty`), `GET /api/screen/index/query?q=&limit=` (400 `empty_query`); mutating (origin-guard): `POST /api/screen/index/refresh` {monitor?, model?} → 503 `capture_unavailable`/`vision_unavailable`.
- UI: панель «Vision-индекс экрана (R-086)» в `ScreenTab.tsx` (status, «Обновить индекс (VLM)», query + matches с bbox_abs).
- Метрики OBS: counter `screen.index.refresh` (result/tier), gauges `screen.index.last_ms` / `.elements.last` / `.vram_mb.last`; journal `kind=index`.
- Тесты: `tests/test_screen_vision_index.py` (моки capture/vision/resources, без моделей и экрана; retention; VRAM-aware снапшоты; e2e REST slim-app).

## Домен DESK (R-125 + R-135) — волна 8 (lane45, issue #192)

Единый read-only доменный статус computer-use: `core/screen/domain.py` (`screen_domain_status()`) + `GET /api/screen/domain/status`. Backends capture/OCR/vision, активный VLM-tier (VRAM-aware `pick_tier`), метаданные последнего screenshot из journal (без пикселей), счётчики automation/gate `screen.*` из OBS-01, gauge `screen.computer_use_success_rate`, ресурсы, targets §10.1. Без новых OS-действий; CRITICAL-gate не ослабляется. UI: панель «Домен DESK» в ScreenTab (R-135 UX-этап). Тесты: `tests/test_lane45_screen_domain.py`.
