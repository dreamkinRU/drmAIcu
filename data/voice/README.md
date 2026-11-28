# data/voice — runtime-данные голосового интерфейса (lane3 VOICE, R-033..R-037)

В git лежат только этот README и `models.json` (каталог). Бинарники моделей и ключи — НЕ коммитятся (см. `.gitignore`: `data/voice/models/`, `data/voice/keys/`, `data/voice/journal.jsonl`, `data/voice/config.json`, `data/voice/consent.json`).

## Куда класть модели (загрузка вручную, без автоскачивания)

- ASR (faster-whisper, tiers small/medium/large): `python -c "from huggingface_hub import snapshot_download; snapshot_download('Systran/faster-whisper-large-v3', local_dir='data/voice/models/asr/faster-whisper-large-v3')"` (аналогично `-small`, `-medium`). Каталог: `models.json → asr.tiers`.
- TTS (Piper голоса .onnx + .onnx.json): скачать из `models.json → tts.voices[].url` в `data/voice/models/tts/<file>`.
- Wake word (openWakeWord, опционально, по умолчанию ВЫКЛ): `models.json → wakeword.models` в `data/voice/models/wakeword/`.
- Cloud ASR ключ (R-037, opt-in): env `DRMAICU_CLOUD_ASR_KEY` или OS credential store — НЕ в `data/voice/keys/` в git.

## Runtime-файлы (создаются автоматически)

- `config.json` — настройки voice (язык, tier, VAD, TTS voice/speed, cloud_asr).
- `consent.json` — явное согласие на cloud ASR fallback (R-037), по умолчанию `enabled: false`.
- `journal.jsonl` — append-only journal «что услышано/сказал» (redaction, cap 5 МБ).

См. `docs/VOICE.md` (архитектура, REST, метрики OBS) и `core/voice/`. В тестах модели НЕ скачиваются — моки/fixtures (`tests/test_voice_*.py`).
