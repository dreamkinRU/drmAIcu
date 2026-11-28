# data/skills/marketplace — локальный маркетплейс пакетов навыков (MKT-01/MKT-02, R-062/R-063)

Локальное хранилище маркетплейса v1.0 (ADR-07: без публикации, только локальный импорт из папки/.zip). В git — только этот README; runtime-файлы в `.gitignore`:

- `index.json` — индекс установленных пакетов (STORAGE_CONTRACT envelope: owner `core/skills/marketplace`, schema_version 1, atomic replace, fail closed на unknown schema). Запись: package_id (`name@version`) → name/version/hash/signer/key_id/alg/source/installed_at/files/provenance.
- `revoked.json` — revoked-лист (envelope): package_id → {name, version, revoked_at, reason, by}. Revoked-пакет не ставится (fail closed) и удаляется из index.json; установленный навык удаляется из `data/skills/<name>/` (с rev-бэкапом в `data/skills/.backups/`).
- `audit.jsonl` — append-only журнал аудита постановок (core/skills/provenance.py): кто (signer/key_id/author), откуда (локальный source), как проверено (alg + content hash + sha256 файлов + sandbox lane5). Без секретов: только key_id, никогда key material.
- `keys/` — локальные ключи подписи `<key_id>.key` (32 байта, 0600, O_EXCL|O_NOFOLLOW). НЕ коммитятся.
- `.staging/` — временная распаковка пакетов перед install.

Контракт и API — `docs/MARKETPLACE.md`; код — `core/skills/marketplace.py`, `core/skills/provenance.py`, `api/routes_skills.py` (`/api/skills/marketplace/*`).
