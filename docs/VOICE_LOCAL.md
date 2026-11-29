# VOICE_LOCAL — локальные voice-модели и провайдеры `local:` (lane27 OFFLINE-VOICE, §9.1, issue #157: R-107/R-108, волна 5)

Local-first: локальный ASR (faster-whisper/CTranslate2) и локальный TTS (Piper) из `data/voice/models/` (gitignored, бинарники НЕ в git), провайдеры регистрируются в существующем канале `core/voice/asr.py`/`tts.py` с префиксом `local:` — реестр провайдеров (core/providers_profile) не меняется. Модули stdlib-only на import; `faster_whisper`/`piper`/`huggingface_hub` — lazy; в тестах — моки, без скачивания моделей.

## Состав (только файлы lane27)

- `core/voice/local_models.py` — каталог (read-only, `data/voice/models.json`) + кэш `data/voice/models/{asr,tts,wakeword}/`: `catalog_entries/find_entry/local_path/is_installed/list_models` (stat, без бинарников), `download(kind, id)` — опционально, с прогрессом (`progress_snapshot()`): ASR через `huggingface_hub.snapshot_download(repo_id, local_dir=...)` в `models/asr/<file>/` (нужен `model.bin`), TTS/wakeword — HTTPS по `url`/`config_url` из каталога (атомарно `.part` → rename). SSRF-gate `_url_ok` = `guards.validate_url` + явный запрет loopback/private/link-local/metadata (как `asr._cloud_url_ok`). `remove(kind, id)` — cache management.
- `core/voice/asr_local.py` — R-107: провайдер `local:<tier>` (small/medium/large). `LocalWhisperBackend` грузит модель из локального каталога (без сети), `LocalASRManager` — LRU-кэш backend'ов, eviction при VRAM usage >= `vram_evict_threshold` (как `asr.py`); `pick_local_tier` — VRAM-aware выбор среди установленных моделей (usage >= порога → меньший tier; длинное audio → large; иначе preferred/наибольший влезающий). Нет локальной модели → `{'success': False, 'code': 'local_model_missing', 'fallback': '...asr.py...'}`.
- `core/voice/tts_local.py` — R-108: провайдер `local:piper` (или `voice='local:<voice-id>'`). `LocalPiperBackend` — Piper из `models/tts/<file>.onnx`; выбор голоса из каталога; регулировка скорости (clamp `tts.min_speed`/`max_speed`); VRAM/CPU-режим (`use_cuda` = VRAM доступна, `unsupported != 0` по OBS-01). Нет голоса → `local_model_missing` + `cloud_fallback: облачный TTS — только opt-in (ADR-09)`.
- `api/routes_voice_local.py` — регистрация одной строкой в `api/__init__.py` (`ALL_ROUTERS`, append). Read-only: `GET /api/voice/local/status` (backends lazy-probe, модели+installed, прогресс скачиваний, RAM/VRAM, провайдеры `local:*`, redacted-конфиг), `GET /api/voice/local/models`. Mutating (origin-guard `check_local_browser_request(require_origin=True)` + глобальный `local_origin_guard` в main.py): `POST /api/voice/local/download` {kind: asr|tts|wakeword, id} — валидация по каталогу, скачивание, journal kind `local_model`, OBS `voice.local.download` (kind, result) + gauges `voice.local.last_download_ms/_bytes`.
- `tests/test_voice_local.py` — моки (`hf_snapshot`/`http_get`/`backend_factory`), без сети: каталог/кэш, download (incl. SSRF-reject), `pick_local_tier`, LRU-eviction, `local:`-интеграция в asr/tts с fallback, REST (slim-окружение как `tests/test_voice_api.py`): read-only status/models, POST download без Origin → 403 `origin_required`, с loopback-Origin → 200, `/api/security/audit` включает `/api/voice/local/download`.
- `src/types/index.ts` — append: `VoiceLocalModelEntry/VoiceLocalProgress/VoiceLocalProviders/VoiceLocalStatusResponse/VoiceLocalModelsResponse/VoiceLocalDownloadResponse`.

## Интеграция в канал (префикс `local:`)

- `core/voice/asr.py` — `transcribe(..., provider='local:<tier>')`: сначала `asr_local` (локальная модель из `data/voice/models/asr/`); успех → ответ с `provider: 'local:<tier>'`; `local_model_missing` → fallback на текущий STT-провайдер этого manager (HF-tier / cloud только по consent R-037), в ответе `provider_fallback: 'local_model_missing'`. `local_only=True` (микрофонный канал R-081) по-прежнему запрещает cloud.
- `core/voice/tts.py` — `synthesize(..., provider='local:piper')` или `voice='local:<voice-id>'`: сначала `tts_local`; `local_model_missing` → fallback на текущий TTS-провайдер engine, в ответе `provider_fallback` (при финальной ошибке — `cloud_fallback: opt-in (ADR-09)`).
- Реестр провайдеров не меняется: регистрация только в канале voice (`local:`-префикс в asr.py/tts.py).

## Модели и скачивание (без автоскачивания)

Каталог — `data/voice/models.json` (в git): ASR tiers `Systran/faster-whisper-{small,medium,large-v3}` (vram_gb 1.0/2.5/6.0), TTS голоса Piper (ru-RU-dmitri-medium, ru-RU-irina-medium, en-US-lessac-medium + `.onnx.json`), wakeword hey_jarvis.onnx. Бинарники — в `data/voice/models/` (уже в `.gitignore`), НЕ коммитятся. Скачивание — только явное: `POST /api/voice/local/download` (опционально, с прогрессом) или вручную (`data/voice/README.md`); рантайм при отсутствии модели НЕ качает сам — fallback на текущий провайдер.

## Метрики (OBS-01) и journal

Counters: `voice.asr.local.runs` (tier), `voice.tts.local.runs` (voice), `voice.local.download` (kind, result). Gauges: `voice.asr.local.last_ms`, `voice.tts.local.last_ms` / `voice.tts.local.p95_ms`, `voice.local.last_download_ms` / `voice.local.last_download_bytes` (+ унаследованные `voice.asr.runs`/`voice.tts.runs`). События `voice.asr_local`, `voice.tts_local`, `api.voice.local.*` с correlation_id. Journal `data/voice/journal.jsonl` (redaction SEC-02): kind `asr` backend `local:<tier>`, kind `tts` backend `local:piper`, kind `local_model` (download).

## Безопасность

Mutating `/api/voice/local/*` — loopback + Origin guard (SEC-01, require_origin). Скачивание моделей — только по URL из каталога, SSRF-gate (`_url_ok`: публичный http/https, без loopback/private/metadata). Модели — не исполняемый код из сети в рантайме не подгружаются «на лету»: сначала явный download в gitignored-кэш. Без secret'ов в коде/логах.

См. также: `docs/VOICE.md` (lane3/lane16 голосовой стек), `data/voice/README.md` (ручная загрузка), `data/voice/models.json` (каталог).
