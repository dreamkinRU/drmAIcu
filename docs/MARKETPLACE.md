# Marketplace — локальный маркетплейс пакетов навыков (MKT-01/MKT-02, R-062/R-063)

**Статус:** DONE (lane8 MKT, issue #119, ветка `vibe/lane8-mkt-phase-e-df2011`). **Граница v1.0 (ADR-07):** только локальный импорт пакетов из локальной папки или `.zip` — никакой публикации и внешних URL (SSRF-guard `guards.validate_url` на любом внешнем вводе); mutating-эндпоинты — только через origin-guard (SEC-01/R-014). R-065 (AUTO-02) исключён из плана (DEFERRED per ADR-08), R-064 (AUTO-01) — следующая волна после Phase D.

## 1. Пакет навыка

Пакет = каталог или `.zip` со строго ограниченным набором файлов (injection отключён, как в R-041): `skill.md` + `tool.schema.json` (формат SKILL-01, `docs/SKILLS.md`) + `manifest.json` (подпись, §2). Любые другие файлы, symlink/reparse, zip-traversal/symlink-entries → `injection_rejected`. Лимиты: `skill.md` ≤ 200 KiB, `tool.schema.json` ≤ 1 MiB, `manifest.json` ≤ 64 KiB.

## 2. Манифест и подпись (MKT-01 / R-062)

`manifest.json` в корне пакета:

```
{
  "schema_version": 1,
  "package": {"name": "...", "version": "X.Y.Z"},
  "files": {"skill.md": "sha256...", "tool.schema.json": "sha256..."},
  "hash": "sha256(canonical payload)",
  "signature": {"alg": "HMAC-SHA256", "key_id": "...", "value": "hmac-sha256 hex"}
}
```

- `hash` = sha256 канонического JSON `{schema_version, package, files}` (sort_keys, без пробелов); `signature.value` = HMAC-SHA256(key, hash).
- Ключи — локальные файлы `data/skills/marketplace/keys/<key_id>.key` (32 байта `os.urandom`, 0600, `O_EXCL|O_NOFOLLOW`; gitignored, только `README.md` каталога в git). В логи/аудит попадает только `key_id`, никогда key material (SEC-02).
- `verify_package_manifest(path) -> {ok, reason, signer, hash, package, files, alg}` — fail closed: `not_found` / `invalid_package` / `injection_rejected` / `missing_manifest` / `unknown_schema` / `manifest_invalid` / `hash_mismatch` / `unknown_key` / `signature_invalid`. Неподписанный пакет **не устанавливается** (fail closed); rev/validate обязателен.
- `sign_package(path, key_id)` — dir → `manifest.json` в каталог; `.zip` → рядом `<stem>.signed.zip`; ключ создаётся локально, если его нет (`key_created: true`).

## 3. Установка и sandbox-контракт (fail closed)

`install_package(path) -> dict` (в `core/skills/marketplace.py`, из менеджера — `SkillManager.install_marketplace_package`, подпись/hash/revocation проверяются **до** распаковки в `data/skills/`):

1. `verify_package_manifest` — без валидной подписи → отказ (`code` = reason).
2. Sandbox-контракт lane5 (вливется первым): `from core.sandbox import verify_package` → `verify_package(path) -> {ok, reason, signer, hash}` — lazy-import; если модуль недоступен → fail closed (`sandbox_unavailable`). `hash` sandbox сверяется с `hash` манифеста (несовпадение → `hash_mismatch`).
3. Revocation: пакет из `revoked.json` → отказ (`revoked`).
4. Распаковка в `data/skills/.staging/`, затем обычный импорт R-041 (`diff rev/validate + sha256` в `data/skills/index.json`, rev-бэкапы, injection отключён), запись в индекс маркетплейса + audit.

## 4. Revocation и provenance (MKT-02 / R-063)

- `revoke(package_id)` (`name@version` или просто `name`): запись в `data/skills/marketplace/revoked.json` (envelope STORAGE_CONTRACT), удаление из `index.json` маркетплейса и удаление установленного навыка из `data/skills/<name>/` (с rev-бэкапом). Revoked-пакет больше не ставится (fail closed, см. §3.3).
- Provenance-цепочка: append-only `data/skills/marketplace/audit.jsonl` (`core/skills/provenance.py::record/tail/chain`) — кто (signer/key_id/author), откуда (локальный `source`), как проверено (`alg`, content `hash`, sha256 файлов, результат sandbox). События: `sign`, `verify`, `install`, `install_rejected`, `revoke`. Цепочка пакета — `chain(package_id)`; в записи индекса — поле `provenance` (who/from/how).
- Все JSON-хранилища — envelope `{owner: "core/skills/marketplace", schema_version: 1, data}` + atomic replace + fail closed на unknown schema (`guards.atomic_write_json` / `load_json_storage`, STORAGE_CONTRACT §8.1). В git — только `data/skills/marketplace/README.md`; `index.json`/`revoked.json`/`audit.jsonl`/`keys/`/`.staging/` — в `.gitignore`.

## 5. REST API (`api/routes_skills_marketplace.py`, один роутер в `ALL_ROUTERS` перед `skills_router`, чтобы `GET /{name}` не затенял)

| Метод | Endpoint | Назначение |
|---|---|---|
| GET | `/api/skills/marketplace` | индекс пакетов + revoked-лист + key ids (read-only) |
| GET | `/api/skills/marketplace/revoked` | revoked-лист (read-only) |
| GET | `/api/skills/marketplace/audit` | хвост audit.jsonl, 200 записей (read-only) |
| GET | `/api/skills/marketplace/chain/{package_id}` | provenance-цепочка пакета (read-only) |
| POST | `/api/skills/marketplace/sign` | `{path, key_id}` → манифест + подпись |
| POST | `/api/skills/marketplace/verify` | `{path}` → `{ok, reason, signer, hash}` (200 ok / 422 fail) |
| POST | `/api/skills/marketplace/install` | `{path}` → fail closed без валидной подписи |
| POST | `/api/skills/marketplace/revoke` | `{package_id, reason?}` → revoked-лист + чистка индекса |

Mutating POST — только через `local_origin_guard` (403 `origin_required` без Origin, SEC-01). Роутер вынесен в отдельный модуль, чтобы guard lane3 (`tests/test_skills_index.py::test_no_publication_surface`: в `api/routes_skills` нет `marketplace`/`publish`/`remote`-путей — ADR-07) оставался зелёным.

## 6. UI

Секция «Маркетплейс пакетов» в `src/components/tabs/SkillsTab.tsx` (хук `useSkills`: `mkt`, `mktAudit`, `mktSign/mktVerify/mktInstall/mktRevoke`; сервис `src/services/skills.ts`): путь к пакету + `key_id`, кнопки Подписать/Verify/Установить, список пакетов со `signer`/`hash` и кнопкой Отозвать, revoked-лист, хвост аудита.

## 7. Тесты

`tests/test_skills_marketplace.py` (21): sign/verify roundtrip (dir + zip), fail closed (unsigned/tampered/bad signature/unknown key/unknown schema/injection/symlink), sandbox-контракт (недоступен → `sandbox_unavailable`, reject → reason, hash mismatch), happy path (индекс + provenance + audit + chain), revocation (блокировка reinstall + удаление из индекса и `data/skills`), e2e REST (origin-guard 403 без Origin, полный flow sign→verify→install→chain→revoke).

**Проверка локально:** `python -m pytest tests/test_skills_marketplace.py -q`, `npm run typecheck`, `npm run build`. Версия НЕ повышена — релиз v3.19.19 за владельцем после merge lane5–lane7.

## 8. Rollback pack (R-181, lane58, волна 10, issue #232)

Package-level rollback поверх существующего signing (v1.0): откат установленного пакета к состоянию ДО его install.

- `core/skills/marketplace.py`: `list_package_backups(package_id)` (read-only, rev-бэкапы через `manager.list_backups`) и `rollback_package(package_id, reason='')` — восстановление skill из последнего rev-бэкапа (`manager.rollback_skill`), отметка `rolled_back` в index.json, audit `rollback_package`. Fail closed: `invalid_package_id` / `index_unavailable` / `not_found` / `revoked` / `no_backup`. Поиск по имени — последний установленный пакет (max `installed_at`, tiebreak по порядку вставки).
- REST: `GET /api/skills/marketplace/backups/{package_id}` (read-only, 404 `not_found`); `POST /api/skills/marketplace/rollback` `{package_id, reason?}` (mutating, origin-guard SEC-01, 200/404/422).
- Тесты: `tests/test_lane58_marketplace_rollback.py` (9): rollback на предыдущую версию (по имени и по точному package_id), fail closed (not_found / invalid / no_backup / revoked), read-only backups, e2e REST (403 без Origin, полный flow sign→install v1→v2→backups→rollback→index).
