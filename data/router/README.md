# data/router/ — runtime-состояние роутера (lane4 ROUTER, R-050/R-051, issue #108)

Каталог runtime-файлов `core/router/` (gitignored, кроме этого README):

- `matrix.json` — кэш capability matrix (R-050): модели, capabilities, VRAM, success-rate, счётчики. STORAGE_CONTRACT §8.1 envelope `{owner: "core/router", schema_version: 1, data}`; запись только через `guards.atomic_write_json` (tmp O_EXCL|O_NOFOLLOW → fsync → os.replace → fsync dir); чтение fail-closed через `guards.load_json_storage` (unknown schema_version → ошибка, без downgrade и без перезаписи).
- `quota.json` — state cloud quota tracker (R-051): hour/day окна tokens/requests/cost per provider + оценки из rate-limit headers (ADR-16). Тот же envelope, та же защита.

Секреты и API-ключи здесь НЕ хранятся (SEC-02): только OS credential store (`core/plugins/secrets.py`), в файлы и логи — только redaction через `api.shared.redact_text` / `core/obs.py`.
