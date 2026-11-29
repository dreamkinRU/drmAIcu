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
- **capabilities**: `GET /api/skills/capabilities` отдаёт `<skill>.<cap>` в формате gateway (`id`, `target`, `permission`, `policy`, `schema`, `source: "skill:<name>"`); permission/policy резолвятся из registry плагина-источника.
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
| POST | `/api/skills/exec` | exec capability через gateway |
| POST | `/api/skills/import` | импорт локального пакета (R-041) |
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

**Injection отключен**: пакет может содержать только `skill.md` + `tool.schema.json`; любые другие файлы, symlink/reparse → `injection_rejected`; код пакета никогда не исполняется (скиллы — данные, не код). **Без публикации v1.0 (ADR-07)**: только локальный индекс, никаких marketplace/remote-эндпоинтов.

Runtime-артефакты gitignored: `data/skills/index.json`, `data/skills/.staging/`, `data/skills/.backups/`.

## 6. Безопасность

- Навыки не исполняют код (ADR-11); markdown-injection не приводит к выполнению — только чтение инструкций.
- Path confinement: имя `^[a-z][a-z0-9_-]*$` + realpath-проверка внутри `data/skills/`; symlink/reparse отклоняются (guards.is_link_or_reparse).
- Все mutating REST — через `local_origin_guard` (Origin loopback, Host loopback, Sec-Fetch-Site); secrets не используются скиллами (только OS credential store плагинов, SEC-02).
- Вызовы capabilities — только через gateway с permission-политикой и single-use tokens (replay → `confirmation_invalid`).

Тесты: `tests/test_skills_format.py`, `tests/test_skills_loader.py`, `tests/test_skills_api.py`, `tests/test_skills_index.py`, `tests/test_skills_ui.py`.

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
