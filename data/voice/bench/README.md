# data/voice/bench — RU-bench локального голоса (R-177, lane56, issue #205, §9.4)

- `ru_phrases.json` — **в git**, детерминированный reference-набор (~50 RU-фраз). Bench его только читает.
- `history.json` — **runtime, в .gitignore**: история запусков bench, envelope STORAGE_CONTRACT §8.1
  (`owner: "core/voice/bench"`, `schema_version: 1`, atomic replace, fail-closed на unknown schema, cap).
- Запуск: `POST /api/voice/bench/run` (origin-guard; без confirmation — R-146), чтение: `GET /api/voice/bench`.
  Пороги: ASR WER ≤ 0.06, TTS p95 ≤ 800 ms; превышение → алерты в `/api/obs/alerts` (R-123) и метрики
  `voice.bench.asr_wer` / `voice.bench.tts_p95_ms` в OBS-01. Модели локальные (data/voice/models/, в .gitignore);
  нет модели → `local_model_missing`, статус UNAVAILABLE, bench не падает (fail-closed).
