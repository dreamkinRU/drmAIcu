# Voice — голосовой интерфейс drmAIcu (lane3 VOICE, R-033..R-037, issue #102)

Local-first, VRAM-aware голосовой интерфейс: локальные ASR/TTS + voice loop через Capability Gateway (R-018). Облако — только опциональный fallback (R-037) с явным согласием. Все тяжёлые зависимости (faster-whisper / piper / openwakeword) грузятся lazy, поэтому `core/voice/**` импортируется stdlib-only, а в тестах используются моки/fixtures без скачивания моделей.

## Состав (свои файлы lane3)

- `core/voice/__init__.py` — пути `data/voice/**` (config/consent/journal/models).
- `core/voice/store.py` — конфиг (`data/voice/config.json`), cloud-consent (`data/voice/consent.json`, по умолчанию ВЫКЛ), append-only journal `data/voice/journal.jsonl` (redaction SEC-02, cap 5 МБ), каталог моделей `data/voice/models.json` + `installed_models()` (stat файлов, бинарники не читаем).
- `core/voice/asr.py` — R-033 hybrid ASR + R-037 cloud fallback: tiers small/medium/large (faster-whisper), VRAM-aware `pick_tier` (при usage ≥ 85% → small + LRU-eviction загруженных backend'ов), длинное аудио → large-v3, низкая confidence → hybrid retry на large; `wer()`; cloud fallback только при consent: `validate_url` + запрет loopback/private, ключ из env `DRMAICU_CLOUD_ASR_KEY`/OS credential store (не в логах), redaction + journal + counter `voice.asr.cloud`.
- `core/voice/vad.py` — R-034: energy-VAD (stdlib, PCM16 RMS, speech_start/speech_end, hangover), push-to-talk, wake word openWakeWord (lazy, по умолчанию ВЫКЛ); false-trigger counter `voice.vad.false_triggers`.
- `core/voice/tts.py` — R-035: локальный TTS (Piper primary, Kokoro fallback), выбор голоса из каталога, clamp скорости 0.5–2.0, строго offline (без сети), journal «что сказано», p95 latency gauge.
- `core/voice/loop.py` — R-036: voice activity loop: речь → ASR → intent → structured action через Capability Gateway (`engine.execute_capability`, WRITE/CRITICAL → `confirmation_required` с single-use token, явное подтверждение голосом «подтверждаю») → TTS-ответ; если intent не capability — ответ локальной LLM (`run_task`, local-first); barge-in (`interrupt()`); метрика e2e p50; journal «что услышано/сказал». `agent_engine.py` не изменяется — loop ходит в gateway через `api.shared.get_engine()` (lazy).
- `api/routes_voice.py` — REST (ниже); регистрация — одна строка в `api/__init__.py` (`ALL_ROUTERS`).
- `src/components/tabs/VoiceTab.tsx` + `TabId 'voice'` в `src/types/index.ts` + tab в `src/App.tsx` + кнопка «Голос» в `src/components/layout/Header.tsx`.
- `data/voice/README.md` + `data/voice/models.json` — каталог моделей и инструкция загрузки; бинарники (`data/voice/models/`), ключи (`data/voice/keys/`), journal/config/consent — в `.gitignore`, НЕ коммитятся.
- `tests/test_voice_asr.py`, `test_voice_vad.py`, `test_voice_tts.py`, `test_voice_loop.py`, `test_voice_api.py` — моки/fixtures ASR/TTS/gateway, e2e REST в slim-окружении (FastAPI-app без nicegui, как `tests/test_e2e_api.py`), без скачивания моделей.

## REST (api/routes_voice.py)

Read-only (под现金 не требуется): `GET /api/voice/status` (backends-probe, конфиг redacted, consent, ресурсы RAM/VRAM из OBS-01), `GET /api/voice/models` (каталог + installed), `GET /api/voice/metrics` (voice.* counters/gauges, события, ресурсы, targets: WER ≤ 12%, TTS p95 ≤ 800 мс, e2e p50 ≤ 1500 мс), `GET /api/voice/journal?limit=`.

Mutating (POST, guard: глобальный `local_origin_guard` из main.py + локальная проверка как в routes_system): `POST /api/voice/transcribe` {audio_b64, language, tier, duration_sec} → ASR; `POST /api/voice/synthesize` {text, voice, speed} → wav base64; `POST /api/voice/turn` {text, confirmation_token?, synthesize?} → полный voice-turn; `POST /api/voice/cloud-consent` {enabled, note} → R-037 opt-in.

Correlation IDs — из `X-Correlation-ID` (OBS-01), все ответы `{'success': ...}`.

## Модели и загрузка (без автоскачивания, без бинарников в git)

Каталог — `data/voice/models.json`: ASR tiers (`Systran/faster-whisper-{small,medium,large-v3}`, vram_gb 1.0/2.5/6.0), TTS голоса Piper (ru-RU-dmitri-medium, ru-RU-irina-medium, en-US-lessac-medium), wake word hey_jarvis.onnx. Загрузка вручную (huggingface_hub / URL из каталога) в `data/voice/models/{asr,tts,wakeword}/` — см. `data/voice/README.md`. В CI/тестах модели не качаются.

## Метрики (OBS-01, core/obs.py)

Counters: `voice.asr.runs` (tier/backend), `voice.asr.cloud`, `voice.tts.runs` (voice), `voice.turns`, `voice.vad.frames` / `voice.vad.speech_frames` / `voice.vad.false_triggers`, `voice.cloud_consent`. Gauges: `voice.asr.last_ms`, `voice.tts.last_ms` / `voice.tts.p95_ms`, `voice.e2e_ms.last` / `.p50` / `.p95`, `voice.vad.rms.last`. Ресурсы RAM/VRAM — `obs.sample_resources()` с принципом «unsupported ≠ 0» (null, не 0.0). Все события проходят redaction и несут correlation_id.

## Безопасность

Cloud ASR (R-037) — только после явного opt-in (`POST /api/voice/cloud-consent`, запись в consent.json + journal + OBS); endpoint проходит SSRF-gate (`guards.validate_url` + запрет loopback/private/metadata), API-ключ только из env/OS credential store и никогда не логируется; transcript в journal — redacted. Mutating `/api/voice/*` защищены loopback+Origin guard (require_origin). VAD/wake word — локально, без облака; wake word по умолчанию выключен.

## UI

Вкладка «🎙 Голос» (Header → `voice`): статус backends + RAM/VRAM, метрики voice с targets, consent-переключатель cloud ASR, текстовый turn (intent → gateway → TTS-ответ с воспроизведением), TTS-тест, таблица моделей (installed), журнал «что услышано/сказано».

## Lane16 VOICE (§8.4, issue #136): R-080/R-081/R-083 — STT-аудит + микрофонный канал + локальный TTS-ответ

- `core/voice/stt_audit.py` (R-080) — матрица «модель → поддержка» по tiers каталога (ru: full; WER-оценка, disk, params, VRAM, latency class, RTF est, роль), `run_benchmarks()` — замеры на сэмплах (WER через `asr.wer`, latency p50/p95, RTF), `recommendations()` — preferred tier по свободной VRAM + long-audio → large-v3 + замечания по целям; отчёт сохраняется в `data/voice/stt_audit.json` (gitignored, НЕ коммитится); цели по умолчанию — конфиг `asr.audit` (wer_target 0.12, p95_ms_target 1500).
- `core/voice/channel.py` (R-081) — микрофонный канал: PCM16-кадры (16 кГц) → EnergyVAD (R-034, speech_start/speech_end) или push-to-talk → сегмент → WAV (stdlib `wave`) → ASR `local_only=True`; в `asr.py` при `local_only` cloud fallback НЕ вызывается — аудио не покидает машину (cloud — только явный opt-in R-037 вне канала); индикация записи `state()['recording']` + gauge `voice.channel.recording`; метрики `voice.channel.frames/segments/ptt`, `voice.channel.segment_ms`; journal kind `channel` (redaction).
- R-083 — локальный TTS-ответ агента: `tts.enabled` (отключаемый) в `TTSEngine.synthesize`, voice из каталога `models.json`, speed clamp min/max, `loop.synthesize_answers` — озвучка ответов в voice loop (R-036); `TTSEngine.status()` → `GET /api/voice/voices`.
- REST (`api/routes_voice.py`): read-only `GET /api/voice/audit` (матрица + runtime + рекомендации + последний отчёт), `GET /api/voice/voices`, `GET /api/voice/channel/state`; mutating под origin-guard: `POST /api/voice/audit/run` (benchmark + samples — только локально, local_only; отчёт → stt_audit.json), `POST /api/voice/channel/push` {chunk_b64, ptt?, transcribe?} (пустой chunk допустим при наличии ptt), `POST /api/voice/channel/reset`, `POST /api/voice/tts/config` {voice?, speed?, enabled?, speak_answers?}.
- UI: `src/components/tabs/VoiceTab.tsx` — секция микрофонного канала (getUserMedia → AudioContext 16 кГц → PCM16 → `/api/voice/channel/push`, PTT-кнопка удержания, индикатор «ИДЁТ ЗАПИСЬ», transcript сегмента подставляется в поле turn), секция STT-аудита (таблица матрицы + рекомендации + кнопка запуска), секция TTS (голос/speed/enabled/speak_answers); `src/services/voice.ts` — типизированные обёртки всех `/api/voice/*`; типы — `src/types/index.ts`.
- Тесты: `tests/test_voice_stt_audit.py` (матрица, бенчмарк на fake transcribe_fn, рекомендации по VRAM, сохранение отчёта, REST + guard), `tests/test_voice_channel.py` (WAV roundtrip, VAD/PTT-сегменты, local_only блокирует cloud, REST channel/voices/tts/config) — моки, без скачивания моделей.

## Lane24 VOICE-INTENT (§8.4, issue #154): R-082 — intent-слой: текст/речь → намерение → capability через Gateway

- `core/voice/intent.py` — `IntentParser.parse(text, source)` → `{ok, intent, entities, confidence, capability, level, params, requires_confirmation, clarify, parser, model, parse_ms, correlation_id}` и `run(parsed, confirmation_token)` → вызов через Capability Gateway (`engine.execute_capability`, R-018; WRITE/CRITICAL → `status=confirmation_required` single-use token, как R-087). Каталог `INTENTS`: intent → capability (`repos.*`, `agent.context.read`, `screen.uia.*`, `providers.status`, `models.list`) + expected level; `chat.answer` — без capability (ответ LLM). Fail-closed: unknown intent или capability вне registry Gateway → `ok=False`/`code=unknown_intent|unknown_capability` + уточняющий вопрос `clarify`, НИ ОДНОГО действия. Entities sanitized (cap ключей/длины) и фильтруются через whitelist `PARAM_KEYS` перед params; Gateway дополнительно валидирует params по schema.
- Local-first (ADR-09): парсинг — локальная модель из registry по task=chat: `resolve_chat_model()` = `core.router.matrix.lookup({'kind': 'chat', 'allow_cloud': False})` → `engine.run_task(mode='fast', model, provider)`; облако — только opt-in (`allow_cloud=True`). Fast-path без LLM: явный capability ID в тексте (`CAP_RE`, валидируется против `list_capabilities()`) и keyword-rules fallback при недоступном LLM. LLM-ответ — строгий JSON (толерантный разбор первого `{...}` блока).
- Логирование каждого intent: OBS-01 (`voice.intent.parsed`/`voice.intent.unknown`/`voice.intent.runs`/`voice.intent.confirmations`/`voice.intent.run_blocked`, gauge `voice.intent.parse_ms.last`, emit `voice.intent`/`voice.intent.run` с correlation_id, intent, capability, parser, model) + journal `data/voice/journal.jsonl` kind=`intent`/`intent_run` (redaction SEC-02 в store). Экспорт модуля — в `core/voice/__init__.py`; singleton `get_parser()`.
- REST (`api/routes_voice.py`): `POST /api/voice/intent/parse` {text, source?} — read-only dry-run (ничего не выполняет; parse → parsed), `POST /api/voice/intent/run` {text | parsed, confirmation_token?, source?} — mutating: origin-guard (`check_local_browser_request(require_origin=True)` + глобальный middleware) → parse → Gateway; WRITE → confirmation_required. Типы — `src/types/index.ts` (`VoiceIntentParsed/ParseResponse/RunResponse`).
- Тесты: `tests/test_voice_intent.py` (24: фейки llm/gateway/caps без engine и моделей — explicit/LLM/rules/unknown parse, sanitization entities→params, run READ auto / WRITE confirm + token, fail-closed блокировки, OBS-01 + journal с correlation_id, REST: регистрация роутов, 403 без Origin, dry-run parse, mutating run).
