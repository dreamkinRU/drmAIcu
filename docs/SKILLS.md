# Skills (навыки) drmAIcu — markdown-first, SKILL-01..04 (R-038..R-041)

Навыки — это расширения агента в формате **markdown-first** поверх Plugin System v1.2 (ADR-11): `.md`-манифест с инструкциями плюс `tool.schema.json`, без Python-кода. Python-плагины (`plugins/`, `core/plugins/`) остаются отдельным low-level слоем и не смешиваются со скиллами. Все действия скилла — только через Capability Gateway (R-018), без прямых side-effects.

## 1. Формат навыка (SKILL-01 / R-038)

Каталог: `data/skills/<name>/` (name — `[a-z][a-z0-9_-]*`, должен совпадать с `name` в манифесте).

```
data/skills/<name>/
  skill.md            # frontmatter (--- ... ---) + markdown-инструкции для агента
  tool.schema.json    # JSON Schema параметров вызова (валидируется при load)
```

Frontmatter — строгий подмножество YAML (плоские скаляры `key: value`, inline-списки `key: [a, b]`, block-списки скаляров), без внешних зависимостей:

```
---
name: repo-status
version: 1.0.0
description: Read-only сводка состояния репозитория через Capability Gateway
author: drmAIcu
capabilities: [repos.status, repos.log, repos.sync_preview]
---

# repo-status

Инструкции для агента...
```

- `name` (обязательный, `[a-z][a-z0-9_-]*`, = имени каталога), `version` (`X.Y.Z`), `description` (обязательный) — обязательные поля; `author` — опционально.
- `capabilities` — непустой список gateway-capabilities `<plugin>.<cap>`, которые скилл expose как `<skill>.<cap>` (например, `repo-status.status` → target `repos.status`). Имена capabilities внутри одного скилла не должны конфликтовать (два target с одинаковым `<cap>` → ошибка load).
- `tool.schema.json` — JSON Schema (подмножество: `type/required/properties/items/enum/minimum/maximum/minItems/maxItems/minLength/maxLength`) с корнем `type: "object"`; валидируется при load (`core/skills/schema.py::validate_schema`) и применяется к params при каждом exec (`validate_params`).
- Лимиты: `skill.md` ≤ 200 KiB, `tool.schema.json` ≤ 1 MiB. Запись атомарная (tmp `O_EXCL|O_NOFOLLOW` → fsync → `os.replace`), symlink/reparse-цели отклоняются.

Бандл: `data/skills/repo-status/` (read-only сводка по `repos.status`/`repos.log`/`repos.sync_preview`).

## 2. Loader & cache (SKILL-02 / R-039)

`core/skills/manager.py::SkillManager` (lazy singleton `get_skill_manager()`, в тестах — `set_skill_manager()`):

- **load**: сканирует `data/skills/`, парсит и валидирует каждый каталог; невалидный скилл не роняет загрузку — попадает в список с `valid: false` и `errors: [...]`.
- **cache + hot-reload**: кэш `name → SkillRecord`, сигнатура = `(mtime_ns, size)` обоих файлов; каждый read (list/get/exec/capabilities) сравнивает сигнатуры и перечитывает только изменённые каталоги.
- **capabilities**: `GET /api/skills/capabilities` отдает `<skill>.<cap>` в формате gateway: `id`, `name`, `skill`, `target`, `permission`, `level` (нормализованный класс read/write/critical — фикс аудита R-067 в своих файлах core/skills/**, не строка permission), `policy`, `access`, `contract_version`, `schema`, `description`, `source: "skill:<name>"`; permission/policy/level резолвятся из registry плагина-источника; для импортированного пакета (R-076, §8) без явного access default минимальный READ.
- **exec**: `POST /api/skills/exec` `{capability, params, confirmation_token?}` → валидация id и params по schema → делегирование в Capability Gateway плагинов `PluginManager.exec(<plugin>, <cap>, params, token)` (permissions + single-use confirmation token, TTL 15 мин, params-hash). Без прямых side-effects.
- **Ошибки — структурные, не падение**: `invalid_capability_id`, `unknown_capability`, `invalid_params`, `plugin_not_running`, `permission_denied`, `confirmation_invalid` (replay/expired token), `unexpected_confirmation`, `capability_failed`, `gateway_unavailable`.
- **Метрика**: `skill_execution_latency_p50` ≤ 200 ms — кольцо последних 512 вызовов + `core/obs` (`skills_exec_total`, `skills_exec_error_total`, gauge `skill_execution_latency_p50_ms`); `GET /api/skills/metrics`.

## 3. REST API (`api/routes_skills.py`, один роутер в `ALL_ROUTERS`)

| Метод | Endpoint | Назначение |
|---|---|---|
| GET | `/api/skills` | список навыков + метрики (read-only) |
| GET | `/api/skills/capabilities` | capabilities `<skill>.<cap>` (read-only) |
| GET | `/api/skills/metrics` | `skill_execution_latency_p50_ms` и счётчики (read-only) |
| GET | `/api/skills/index` | локальный индекс пакетов (read-only, R-041) |
| GET | `/api/skills/{name}` | детали навыка (schema, instructions, files sha256) |
| GET | `/api/skills/{name}/source` | сырой `skill.md` + `tool.schema.json` |
| GET | `/api/skills/{name}/verify` | rev/validate установленного пакета: sha256 файлов на диске vs index.json (read-only, R-076) |
| POST | `/api/skills/exec` | exec capability через gateway |
| POST | `/api/skills/import/preview` | diff-просмотр пакета ДО установки + checks (injection/manifest/sandbox) + single-use review_token (R-076, §8) |
| POST | `/api/skills/import` | импорт локального пакета dir/.zip; опциональный review_token из preview (R-041 + R-076) |
| POST | `/api/skills` | создать навык (валидация до записи) |
| PUT | `/api/skills/{name}` | обновить (rev-бэкап, fail-closed откат при невалидном) |
| POST | `/api/skills/{name}/validate` | dry-run валидация черновика |
| POST | `/api/skills/{name}/preview` | unified diff + валидация без записи |
| POST | `/api/skills/{name}/rollback` | откат к последнему rev-бэкапу |
| DELETE | `/api/skills/{name}` | удалить (с бэкапом в `.backups/`) |

Формат ответов как у остального API: `{'success': True, ...}` / `{'success': False, 'error', 'code'}`. Mutating-запросы защищены глобальным `local_origin_guard` (require_origin=True, loopback Origin/Host, SEC-01/R-014).

## 4. UI-редактор (SKILL-03 / R-040)

Таб «Навыки» (`src/components/tabs/SkillsTab.tsx`, `src/hooks/useSkills.ts`, `src/services/skills.ts`, TabId `'skills'` в `src/types/index.ts`, кнопка в `Header.tsx`, рендер в `App.tsx`): список навыков со статусом валидации и capabilities, превью capabilities (id → target, permission/policy, schema), редактор `skill.md` + `tool.schema.json`, кнопки **Валидация** (dry-run), **Preview diff**, **Сохранить** (rev-бэкап), **Откат**, **Удалить**, панель exec capability (params JSON + confirmation token), панель локального индекса и импорта.

## 5. Локальный индекс пакетов (SKILL-04 / R-041)

`data/skills/index.json` — STORAGE_CONTRACT envelope (`owner: "core/skills"`, `schema_version: 1`, atomic replace, fail closed на unknown schema_version). Запись: `packages[name] = {version, files: {skill.md: sha256, tool.schema.json: sha256}, source, imported_at}`.

Импорт (`POST /api/skills/import` `{source: <локальный каталог>}`) = **diff rev/validate + хеш в манифесте**: пакет валидируется до любой записи, staging в `data/skills/.staging/`, unified diff против установленного, применение с rev-бэкапом в `data/skills/.backups/<name>/<rev>/`, sha256 обоих файлов пишется в index.json.

**Injection отключен**: пакет может содержать только `skill.md` + `tool.schema.json`; любые другие файлы, symlink/reparse → `injection_rejected`; код пакета никогда не исполняется (скиллы — данные, не код). **Без публикации v1.0 (ADR-07)**: только локальный индекс, никаких marketplace/remote-эндпоинтов; если в пакете есть manifest.json — подпись+hash проверяются ВСЕГДА (fail closed, §8). См. §8 — import-before-trust (R-076).

Runtime-артефакты gitignored: `data/skills/index.json`, `data/skills/.staging/`, `data/skills/.backups/`.

## 6. Безопасность

- Навыки не исполняют код (ADR-11); markdown-injection не приводит к выполнению — только чтение инструкций.
- Path confinement: имя `^[a-z][a-z0-9_-]*$` + realpath-проверка внутри `data/skills/`; symlink/reparse отклоняются (guards.is_link_or_reparse).
- Все mutating REST — через `local_origin_guard` (Origin loopback, Host loopback, Sec-Fetch-Site); secrets не используются скиллами (только OS credential store плагинов, SEC-02).
- Вызовы capabilities — только через gateway с permission-политикой и single-use tokens (replay → `confirmation_invalid`).

Тесты: `tests/test_skills_format.py`, `tests/test_skills_loader.py`, `tests/test_skills_api.py`, `tests/test_skills_index.py`, `tests/test_skills_ui.py`, `tests/test_skills_import_guard.py` (R-076).

## 7. Контракт v2 (SKILL-02 / R-074) и файловые скиллы (SKILL-03 / R-075) — lane12, issue #127

**Контракт v2** (`core/skills/contract_v2.py`) — поверх формата v1.0 (ADR-11), обратная совместимость: v1-скиллы грузятся и исполняются как раньше (`format_version: "1.0"`, access резолвится из permission level gateway); v2 добавляет к frontmatter ключи `contract: "2.0"` и `access: READ|WRITE|CRITICAL` (skill-level default), а `capabilities` могут быть mapping-entries (block-список):

```
---
name: file-ops
version: 2.0.0
contract: "2.0"
access: READ
capabilities:
  - target: files.read
  - target: files.write
    access: WRITE
  - target: files.delete
    access: CRITICAL
---
```

- Валидация при загрузке fail closed (`contract_v2.validate_contract`): невалидный v2-скилл → `valid: false` + `errors`, exec отклоняется; у каждой capability должен быть резолвимый access class; для `files.*` он обязан совпадать со встроенным (`FILE_CAPS`).
- Регистрация в Gateway как capability: `<skill>.<cap>` → target, единый exec через `POST /api/skills/exec` (скилл = переиспользование существующего механизма, не второе исполнение). `GET /api/skills` и `GET /api/skills/capabilities` отдают `access` и `contract_version`; `GET /api/skills/contract` — описание контракта v2 (access-классы, files-capabilities).
- Миграция: `contract_v2.migrate_v1_to_v2(meta)` → валидный v2-meta (`contract: "2.0"`, mapping-entries), round-trip через `models.dump_frontmatter`.

**Файловые скиллы (R-075)** (`core/skills/fileskill.py`, reserved-namespace `files.*`): `files.read`/`files.list`/`files.search` (чтение/обзор/поиск — READ), `files.write` (WRITE), `files.delete` (CRITICAL) — строго в границах FILE-01:

- пути только через safe_path-confinement (правила `patch_engine.safe_path`: запрет traversal/backslash/drive/NUL, realpath-containment внутри project base) — fail closed, никакого symlink-escape;
- symlink/reparse point — категория `link`, action `keep` (FILE-01): не читается через, не является target atomic-записи, не удаляется через API, не обходится при обзоре/поиске;
- critical/system-области (`guards.is_critical_rel`) = CRITICAL: запись в них поднимает класс до CRITICAL, удаление запрещено (`critical_forbidden` — только вручную);
- секреты `data/plugins/secrets/` никогда не читаются/не ищутся (SEC-02);
- WRITE/CRITICAL — только через single-use confirmation token gateway (R-018: TTL 15 мин, params-hash, replay → `confirmation_invalid`); без token → `confirmation_required` + pending confirmation; `expected_sha` для write — integrity (`sha_mismatch` → fail closed); запись атомарная (tmp O_EXCL|O_NOFOLLOW → fsync → os.replace);
- REST: `POST /api/skills/files/{read,list,search,write,delete}` (mutating — origin-guard SEC-01); file-capability скилла исполняется и через `POST /api/skills/exec` (`<skill>.<cap>` с target `files.*`).

**Marketplace (ADR-07)**: rev/validate обязателен для file-скиллов — локальные unsigned create/update/import пакетов с capabilities `files.*` отклоняются с code `marketplace_required` (fail closed); установка только через signed marketplace package (`sign` → `verify` → revocation → sandbox → install).

Тесты: `tests/test_skills_contract_v2.py`, `tests/test_skills_fileskill.py`.

## 8. Import-before-trust (SKILL-04 / R-076, lane14, issue #134)

Импорт пакетов — **без доверия к коду**: пакет = данные (skill.md + tool.schema.json [+ manifest.json]), код никогда не исполняется. Все шаги fail closed, единый guard — `core/skills/import_guard.py`.

Пайплайн (preview → install, разделены REST-эндпоинтами):

1. **Diff-просмотр ДО установки** — `POST /api/skills/import/preview` `{source}`: сканирование + sha256 + manifest + sandbox + валидация контракта + unified diff относительно текущей установки; **никаких записей на диск**. В ответе — single-use `review_token` (TTL 15 мин, привязка к realpath(source) + content hash; in-memory `ReviewTokenStore`, как single-use confirmation tokens gateway R-018).
2. **Установка** — `POST /api/skills/import` `{source, review_token?}`: если `review_token` передан — обязан быть валидным (single-use; replay/чужой пакет → `review_token_invalid`); без token импорт остаётся backward compatible. Далее: staging в `data/skills/.staging/` (запись O_EXCL|O_NOFOLLOW), rev-бэкап в `.backups/<name>/<rev>/`, запись, **rev/validate обязателен** — повторный sha256 установленных файлов сверяется с пакетом (mismatch → rollback, `hash_mismatch`), запись в `index.json` `{files sha256, rev, revs (≤50), signed, manifest_hash, content_hash, source, imported_at}` + audit-событие `import` в `data/skills/marketplace/audit.jsonl` (provenance).
3. **rev/validate установленного** — `GET /api/skills/{name}/verify` (read-only): sha256 файлов на диске vs `index.json` → `{ok, indexed, rev, mismatches}` (tamper → `ok:false` + mismatches).
4. **Подпись + hash в манифесте проверяются всегда**: если в пакете есть `manifest.json` — `Marketplace.verify_package_manifest` (HMAC-SHA256 + content hash + per-file sha256, ключ из `data/skills/marketplace/keys/`); любая ошибка (hash_mismatch/signature_invalid/unknown_key/...) → fail closed; пакет считается signed только при `ok`. Unsigned local пакет допустим, но default access минимальный.
5. **Разрешения по умолчанию минимальные (READ)**: импортированный пакет (запись в index.json с `rev`/`imported_at`) без явного `access` в contract v2 получает `access: "READ"` в `GET /api/skills/capabilities` (не резолвится из permission level gateway); локально созданные (не импортированные) скиллы — как раньше (резолв из gateway level).
6. **Sandbox-контракт** — `core.sandbox.verify_package(path)` через lazy-import; модуль недоступен или ошибка → fail closed (`sandbox_unavailable`/`sandbox_error`); для signed пакетов требуется `ok` (+ сверка hash с манифестом при наличии). Marketplace вызывает `import_package(..., sandbox_verified=True)` после своей проверки sandbox на исходном path.
7. **Injection закрыт fail closed**: allowlist файлов, symlink/reparse (файл и каталог), выход за границу каталога, zip-traversal/symlink-entries/dup-entries, лимиты размеров (skill.md ≤ 200 KiB, tool.schema.json ≤ 1 MiB, manifest.json ≤ 64 KiB), только локальный source (dir или .zip; никаких URL — ADR-07).

REST: `POST /api/skills/import/preview`, `POST /api/skills/import`, `GET /api/skills/{name}/verify` (mutating — под `local_origin_guard`, SEC-01/R-014). UI: панель «Локальный индекс пакетов» в SkillsTab — Preview (diff + checks + review_token) → Импорт (с token), per-skill кнопка Verify, rev/signed-бейджи в index.

Фиксы аудита R-067 в своих файлах (`core/skills/**` только; `core/plugins/**` и gateway в `agent_engine.py` не тронуты — туда только репорт): `GET /api/skills/capabilities` отдает нормализованный `level` (read/write/critical через `core.plugins.permissions.permission_level`), а не полную строку permission — см. §2.

Тесты: `tests/test_skills_import_guard.py` (18): scan dir/zip + injection (extra/symlink/traversal/oversize/bad zip), manifest signed ok + tamper fail closed, sandbox unavailable → fail closed, review_token single-use/replay/mismatch, rev/revs в index.json, validate_installed ok + tamper, default READ для импортированных, e2e REST (origin-guard 403, preview→import→verify flow).

## 9. Исполняемые гейты (gate: во frontmatter)

Помимо инструкций для агента, скилл может объявить **исполняемый гейт** — машиночитаемые правила, которые раннер `scripts/skill_gate.py` исполняет над изменёнными файлами в pre-push и CI (fail-closed, exit 1):

```
---
name: ui-contracts
gate:
  - scope: [src/**/*.tsx]                        # glob изменённых файлов (поддерживается **)
    checks: [i18n-only, testid-on-interactive, version-sync]
    ci: frontend                                   # docs-only | frontend | full | all
---
```

- Валидация при load fail-closed (`core/skills/models.py::validate_gate`): невалидный `gate:` → скилл `valid: false`.
- Раннер stdlib-only: `python scripts/skill_gate.py [--base origin/main...HEAD] [--skills a,b] [--report gate-report.json] [--all] [--json]`. Вывод: `GATE FAIL <skill> <check> <file>:<line>: <msg>` + JSON-отчёт.
- Allowlist legacy-нарушений: `data/skills/<name>/gate-allowlist.txt`, строки `<check> <file>` (`*` — любой файл). Удаляй записи по мере рефакторинга.
- Зарегистрированные checks: `i18n-only`, `testid-on-interactive`, `version-sync` (ui-contracts); `branch-not-main`, `clean-worktree`, `no-divergence` (repo-status, repo-level); `md-app-served-images` (images-inline).
- pre-push (opt-in): `git config core.hooksPath .githooks` → `.githooks/pre-push` гоняет раннер перед push. CI: шаг `Skill gates` в job `engine` (`.github/workflows/ci.yml`) + артефакт `skill-gate-report-<mode>`.
- Тесты: `tests/test_skill_gate.py` (временный git-репо в tmp_path).
