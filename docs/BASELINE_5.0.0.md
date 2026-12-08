# Baseline 5.0.0 — Stage 0 report

Дата: 2026-12-08 · База: ветка `vibe/5.0.0-architecture-9ab65e` (от main @ 493d065) · Версия: 4.1.182

## Команды и результаты

| Проверка | Команда | Результат |
|---|---|---|
| Синхронизация версий | `python scripts/sync_version.py --check` | OK (exit 0) |
| Backend-тесты | `python -m pytest tests -q` | **2028 passed, 3 skipped** (242s) |
| Characterization (новые) | `python -m pytest tests/test_baseline_5_0_characterization.py -q` | 11 passed |
| Typecheck | `npm run typecheck` (tsc --noEmit) | OK |
| Build | `npm run build` | OK (2.1s, chunk-size warning only) |

## Известные исключения (вне объёма 5.0.0)

- `studio/merge_gate/tests`, `studio/monitor/tests` — collection error: нет модуля `mistralai.workflows` в dev-окружении (Mistral SDK studio-зона, не относится к ядру продукта).

## Что зафиксировано characterization-тестами

- `version.VERSION` — формат X.Y.Z, единый источник
- `agent_engine.validate_params` — возвращает список ошибок, пустой = OK
- `CapabilityGateway.execute` — deny-by-default (`unknown_capability`)
- `agent_engine.PROVIDER_PROTOCOL_META` — ключи ollama/openrouter, наличие protocol-полей
- `patch_engine.safe_path` — `../` и абсолютные пути → None, относительный путь внутри репо → abs path
- `patch_engine.sha('hello')` — известный вектор SHA-256
