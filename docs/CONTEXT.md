# CONTEXT — кураторский контекст агента (R-113 · CTX-01, lane30, issue #160, волна 6)

В контекст (промпт) попадают **только нужные файлы/доки**, а не весь проект. Слой живёт **над** `agent_engine.py` (engine не изменяется): профили + read-only preview + лимит по контексту. Интеграция с engine — только через публичные read-функции `core.context` (`build_context`/`preview`), если понадобится.

## Профили (сессионные, in-memory)

| Профиль | Что включает | max_tokens |
|---|---|---|
| `minimal` | `README.md`, `docs/AGENT_NOTES.md`, `docs/HANDOFF.md`, `docs/ARCHITECTURE.md` | 2000 |
| `roadmap-work` (default) | продуктовые доки: `README.md`, `docs/ROADMAP_CONSOLIDATED.md`, `docs/ROADMAP_ARCHIVE.md`, `docs/HANDOFF.md`, `docs/ARCHITECTURE.md`, `docs/CHANGELOG.md`, `docs/NEW_FEATURES.md` | 8000 |
| `debug` | вся `docs/*` + код (`core/*`, `api/*`, `tests/*`, корневые `agent_engine.py`/`patch_engine.py`/`guards.py`/`main.py`) | 16000 |
| `voice` | `docs/VOICE.md`, `core/voice/*`, `api/routes_voice*`, `src/components/tabs/VoiceTab.tsx` | 8000 |

Профиль для сессии задаётся через `POST /api/context/profile` (mutating — под origin-guard SEC-01/R-014: loopback + валидный `Origin`, глобальный middleware `local_origin_guard` в `main.py` + локальная проверка в `api/routes_context.py`). По умолчанию — `roadmap-work`; после рестарта процесса — снова default (сессия in-memory, на диск не пишется).

## Лимит и усечение по приоритету

- Бюджет: `max_tokens` профиля, clamp 512..32768; запросом можно сузить (`max_tokens=`), оценка токенов как в engine: `max(1, chars // 4)`.
- Порядок приоритета при усечении: **продуктовые доки (ROADMAP/HANDOFF/ARCHITECTURE/CHANGELOG/...) → код (*.py/*.ts/*.tsx) → остальное**. Внутри tier — по score (query-термины в имени/путе/шапке файла + RAG-score), затем по пути.
- Файл целиком, если влезает в остаток бюджета; иначе усекается с маркером `[обрезано по max_tokens]`; если остаток < 128 токенов — файл dropped (`reason: "budget"`).

## Связка с R-115 (RAG, lane31)

Индекс RAG используется **только для подбора файлов** (не содержимое чанков в промпт): хук `core.context.set_ranker(fn)` (`fn(query, rels) -> {rel: score}`) + lazy-вызов `core.rag.score_files` если модуль появился. Без ранкера — эвристика по query.

## REST API (`api/routes_context.py`, регистрация — append в `api/__init__.py` ALL_ROUTERS)

- `GET /api/context`, `GET /api/context/profiles` — список профилей + текущий (read-only).
- `GET /api/context/current` — текущий профиль + preview.
- `GET /api/context/preview?profile=&query=&max_tokens=` — read-only «что уйдёт в контекст»: список файлов (`path/tier/score/chars/tokens/included/truncated/reason`) + `total_tokens`, `max_tokens`, `dropped`. Сессию **не меняет**.
- `GET /api/context/build?profile=&query=&max_tokens=` — сборка контекстного блока (read-only, формат как `bootstrap_context`: `files/chars/tokens/context`).
- `POST /api/context/profile` `{profile}` — смена профиля сессии (mutating, origin-guard, 400 `unknown_profile`/`profile_required`); в ответе — preview нового профиля.

Типы фронтенда — `src/types/index.ts` (`ContextProfileInfo`, `ContextFileEntry`, `ContextPreview`, `ContextProfilesResponse`, `ContextPreviewResponse`, `ContextBuildResponse`, `ContextSetProfileRequest/Response`).

## Безопасность

- Только чтение внутри project BASE: `patch_engine.safe_path` (fail closed на traversal/drive/NUL), symlink/reparse — пропускаются (`guards.is_link_or_reparse`).
- Никогда не читаются: `data/` (в т.ч. `data/plugins/secrets/` — SEC-02), критичные конфиги (`settings.json`, `config.json`, `agents.json`, `pipelines.json`, `patch_manifest.json`), расширения вне allowlist `{.md, .py, .ts, .tsx, .json}`, skip-dirs (`.git`, `node_modules`, `__pycache__`, `dist`, ...). Лимиты: 600 кандидатов, 512 КБ на файл.
- Preview/build — read-only, без Origin; единственный mutating endpoint (`POST /api/context/profile`) — под loopback+Origin guard (покрыт `GET /api/security/audit`).

## Проверка

`python -m pytest tests/test_context_profiles.py -q` (unit + e2e REST: read-only без Origin → 200, POST без Origin → 403 `origin_required`, чужой Origin → 403, валидный → 200/400), полный `pytest tests -q`, `npm run typecheck`, `npm run build`, `npm run test:frontend`.
