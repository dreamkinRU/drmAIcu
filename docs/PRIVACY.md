# PRIVACY — приватный режим drmAIcu (R-099, LOCAL-05)

**Статус:** DONE — lane29 PRIVACY (issue #159, волна 6), ветка `vibe/lane29-privacy-r099-df2011`. Версия НЕ повышена (релиз — владелец).

**Идея:** один глобальный toggle `privacy_mode` — «не уходить наружу». Local-first: при включённом режиме любой внешний (non-loopback) вызов запрещён fail-closed ДО сети.

## 1. Семантика (fail-closed)

- `privacy_mode=ON` → внешние вызовы **блокируются до сети**: router/failover cloud-hops исключаются из цепочки (`build_chain`, reason `R-099 privacy_mode=ON…`) и дополнительно блокируются в `run()` (`skipped: privacy_blocked`, journal + OBS `router.privacy.blocked`); MCP external (non-loopback URL) отклоняется в `core/mcp/transports.validate_mcp_url` с причиной privacy; исходящие URL провайдеров — только loopback (`failover.guarded_base_url` → `core.privacy.check_url_external`).
- `privacy_mode=OFF` (по умолчанию, fresh install) — обычное поведение.
- Состояние читается fail-closed: `CORRUPT`/`UNKNOWN_SCHEMA` state.json трактуются как `ON`; запись — со storage write-guard (no downgrade, unknown schema → ошибка, а не перезапись).

## 2. Redaction секретов (SEC-02) — всегда, даже при OFF

- `core/privacy.py` → `redact()`/`redact_obj()` используют `api/shared.redact_text` (единая точка redaction) в точке исходящего запроса; fallback — локальный regex по secret-ключам.
- Журнал `data/privacy/journal.jsonl` пишется уже redacted; ключи `password|token|secret|api_key|authorization|credential` → `***`.
- Секреты ключей провайдеров — только env (`DRMAICU_<PROVIDER>_API_KEY`) / OS credential store, никогда не в `data/` и не в журналах.

## 3. Хранение (STORAGE_CONTRACT §8.1)

- `data/privacy/state.json` — envelope `{owner: 'privacy', schema_version: 1, data: {privacy_mode, updated_at, note}}`; запись atomic (tmp O_EXCL|O_NOFOLLOW → fsync → os.replace → fsync dir), symlink/reparse → отказ (`guards.atomic_write_json`).
- `data/privacy/journal.jsonl` — append-only, redaction, cap 1 MB (при переполнении — вторая половина).
- В git — только `data/privacy/README.md`; runtime-файлы в `.gitignore`.

## 4. REST API

- `GET /api/privacy/status` — read-only: `{success, privacy_mode, storage_state, external_calls: blocked|allowed, redaction, scope, updated_at, state_file, correlation_id}`.
- `GET /api/privacy/journal?limit=50` — read-only журнал переключений (уже redacted).
- `POST /api/privacy/mode` — mutating toggle `{enabled: bool, note?: str}`; origin-guard SEC-01 (глобальный middleware в main.py + локальная проверка); `400 bad_enabled` если не bool; `409 write_guard` при unknown schema_version.
- Роутер зарегистрирован в `api/__init__.py` (`privacy_router` в `ALL_ROUTERS`, append).

## 5. UI

- `src/components/layout/PrivacyBadge.tsx` — бейдж в Header (poll `GET /api/privacy/status` каждые 5 с, клик → `POST /api/privacy/mode`); ON — 🔒 rose, OFF — 🌐 gray.
- Header.tsx — только import + одна строка `<PrivacyBadge />` (минимальный конфликт); тип `PrivacyStatus` — append в `src/types/index.ts`.

## 6. Связанные файлы

- `core/privacy.py` — check/toggle/hook (`is_enabled`, `set_mode`, `status`, `guard_external`, `check_url_external`, `redact`, `journal_append/read`).
- `api/routes_privacy.py` — REST. `core/router/failover.py` — хуки (append). `core/mcp/transports.py` — хук validate_mcp_url (append).
- `tests/test_privacy_mode.py` — 18 тестов (storage fail-closed, envelope, redaction, REST origin-guard, failover/MCP хуки).
- Не тронуты: `agent_engine.py`, `guards.py`, `api/shared.py`, `main.py`, `core/obs.py` (метрики не добавляем), `core/plugins/**`, волна 5 (voice/vibe/providers).

## 7. Облачные провайдеры: allowlist no-training (owner decision §12.3 п.5, issue #230, 01.12.2026)

- Политика: cloud-hops по умолчанию разрешены только провайдерам из allowlist, не использующим запросы для обучения (no-training/zero-retention). Allowlist ведётся в `data/router/providers.json` (поле `no_training` у cloud-провайдеров): `groq`, `together`, `huggingface`, `gemini` — `true`; `openrouter` — `false` (маршрутизирует на сторонние upstream, требует ручного opt-in владельца).
- Расширение allowlist — только явным решением владельца с append-only записью в `docs/ROADMAP_CONSOLIDATED.md` §12.3; автоматического добавления провайдеров нет.
- Allowlist задаёт потолок, но не заменяет `privacy_mode` (R-099) и opt-in `allow_cloud` (ADR-09): любой внешний вызов при `privacy_mode=ON` блокируется независимо от allowlist.
