# data/router — runtime-данные роутера моделей (lane4 FAILOVER, R-052/R-053, issue #109)

В git лежат только этот README и `providers.json` (каталог провайдеров/моделей: tier local/cloud, free/paid). Runtime-файлы — НЕ коммитятся (см. `.gitignore`: `data/router/config.json`, `data/router/consent.json`, `data/router/journal.jsonl`, `data/router/keys/`).

## Триггер переключения — ТОЛЬКО quota 429 (ADR-12 §12.1, вариант A, R-053)

Failover-цепочка `local -> cloud free -> cloud paid` переключается только при HTTP 429 (rate-limit/quota). timeout, 5xx, context_overflow, обрыв соединения — переключения НЕ вызывают (никаких эвристик, никакого YAML-fallback-списка). Circuit breaker per hop: cooldown 60 с, max_hops 3.

## Runtime-файлы (создаются автоматически)

- `config.json` — настройки роутера (cooldown_sec, max_hops, cloud_free_enabled, paid_opt_in).
- `consent.json` — явное согласие на cloud paid (opt-in, по умолчанию `enabled: false`; нет silent fallback на paid). Меняется через `POST /api/failover/paid-consent` из UI (вкладка «Роутер»).
- `journal.jsonl` — append-only журнал переключений (redaction SEC-02, cap 5 МБ): hop_ok / switch (429) / no_switch / skip_breaker / exhausted / consent / breaker_reset.
- `keys/` — НЕ используется для хранения ключей в git: ключи — только env `DRMAICU_<PROVIDER>_API_KEY` или OS credential store (keyring), см. `core/router/failover.py: resolve_api_key`.

Все исходящие URL провайдеров проходят `guards.validate_url` (SSRF, SEC-01). См. `docs/FAILOVER.md` и `core/router/` (`failover.py`, `triggers.py`; matrix/quota — параллельная lane4 ROUTER, issue #108). В тестах runtime НЕ используется — модели/фикстуры (`tests/test_failover_*.py`).

## Matrix и quota (lane4 ROUTER, issue #108)

- `matrix.json` — кэш capability matrix (R-050): модели, capabilities, VRAM, success-rate, счётчики. STORAGE_CONTRACT §8.1 envelope `{owner: "core/router", schema_version: 1, data}`; запись только через `guards.atomic_write_json` (tmp O_EXCL|O_NOFOLLOW → fsync → os.replace → fsync dir); чтение fail-closed через `guards.load_json_storage` (unknown schema_version → ошибка, без downgrade и без перезаписи).
- `quota.json` — state cloud quota tracker (R-051): hour/day окна tokens/requests/cost per provider + оценки из rate-limit headers (ADR-16). Тот же envelope, та же защита.
Секреты и API-ключи здесь НЕ хранятся (SEC-02): только OS credential store (`core/plugins/secrets.py`), в файлы и логи — только redaction через `api.shared.redact_text` / `core/obs.py`.

## Allowlist приватности cloud-провайдеров (issue #230, §12.3 п.5, 01.12.2026)

Решение владельца — вариант (a): cloud-доступ по умолчанию только к провайдерам без обучения на данных (no-training/zero-retention). В `providers.json` у cloud-провайдеров задано поле `no_training`: `groq`/`together`/`huggingface`/`gemini` = `true` (в allowlist), `openrouter` = `false` (вне allowlist, т.к. маршрутизирует на сторонние upstream). Расширение allowlist — только явным решением владельца (append-only запись в `docs/ROADMAP_CONSOLIDATED.md` §12.3). Без изменений кода.
