# Архитектура drmAIcu

**Версия 3.19.27 Model** · Обновлено: 28.11.2026 · Единый источник версии — `version.py` · PR #10–#143 и патчи 144–176

**Для нового исполнителя:** начните с [ROADMAP_CONSOLIDATED.md](ROADMAP_CONSOLIDATED.md); этот документ описывает архитектуру, а текущие приоритеты и статусы задач находятся в ROADMAP_CONSOLIDATED.

## Компоненты
- **main.py**: точка сборки приложения на NiceGUI/FastAPI (порт 8080): CORS, монтаж роутеров, UI-консоль и рестарт; REST-маршруты разнесены по доменам в `api/` (`routes_system`, `routes_agents`, `routes_providers`, `routes_patches`, `routes_project`), общие зависимости (пути, конфиг, лог ядра, реестр движка) — в `api/shared.py`.
- **patch_engine.py**: Чистое ядро движка патчей (без NiceGUI): `safe_path`, two-phase атомарные транзакции, `TX_LOCK`, `expected_sha`, манифест, бэкапы. Его импортируют и тесты, и UI.
- **agent_engine.py (v2.3+)**: Асинхронный движок ИИ с поддержкой `run_task` и потокового `stream_task` для локальных (Ollama, Strata, LM Studio, Bionic) и облачных (Groq, OpenRouter, Together, Hugging Face, Gemini) провайдеров.
- **src/App.tsx (v.3.10.0 Model)**: React-панель управления (порт 5173), работающая через Vite Proxy.
- **core/plugins/**: Plugin System v1.0 — PluginManager (registry/loader/lifecycle/permissions/settings/secrets/events/confirmations), REST `/api/plugins/*` (`routes.py`), контракт `docs/PLUGIN_API_CONTRACT.md`. Repos Plugin — `plugins/repos/` (работа с локальными и сетевыми git-репозиториями: status/log/branches/diff/read_file — auto READ; add/commit/pull/push/fetch/checkout/sync — WRITE с подтверждением; Sync = полная замена `sync.bat`; авторизация как в локальном git, allowlist Git CLI). Этап 5 — мост PATCHMASTER ↔ Sync: `repos.patch_status` (READ/auto) читает журнал патчей движка (только чтение; запись исходников — у `patch_engine.apply_patch`) и подсвечивает несинхронизированные файлы патчей. Данные плагинов — `data/plugins/` (в .gitignore).
- **core/updater/**: отдельный Update Manager, не использующий Repos Sync. API `/api/updates/*` и вкладка «Обновление» запускают мастер из 3 шагов: анализ/fetch → backup + fast-forward → restore --index + зависимости/build. Локальные изменения сохраняются в отдельную Git ref `refs/drmaicu/update-backups/<id>`, состояние операции — `data/updater/journal.json`. Подробности и ограничения: `docs/UPDATE_MANAGER.md`.
- **updater UI (v3.19.25, R-170/UPD-08)**: `updateSteps(state, nothingToApply)` — при CHECKED + behind=0 шаг 2 не active, а pending (фикс зависшего «Выполняется…» после «Входящая синхронизация» без входящих).
- **core/sandbox/** (v3.19.19, R-060/R-061)**: OS-sandbox сторонних Python-плагинов/MCP — Windows AppContainer/restricted token, Linux namespaces+seccomp; allowlist сети/файлов, `verify_package()` (контракт для marketplace), метрика `sandbox_violations_blocked`, журнал `data/sandbox/violations.jsonl`. См. `docs/SANDBOX.md`.
- **core/agents/** (v3.19.19, R-057/R-059)**: multi-agent council (`run_council` → verdict/votes/provenance) + EventBus (allowlist событий, JSONL `data/agents/events.jsonl`). См. `docs/AGENTS_COUNCIL.md`.
- **core/skills/** (v3.19.16 + v3.19.19/20)**: SkillManager + contract v2 (`contract_v2.py`, R-074) + файловые скиллы (`fileskill.py`, R-075) + подписанный локальный маркетплейс (`marketplace.py`/`provenance.py`, R-062/R-063, ADR-07 — без публикации). См. `docs/SKILLS.md`, `docs/MARKETPLACE.md`.
- **core/vibe/** (v3.19.18–20)**: vibe-цикл + checkpoint/resume (R-058) + autonomous AutoLoop (R-064, kill-switch, лимиты, `auto_loop_tasks_per_hour`). См. `docs/VIBE.md`.
- **core/mcp/** (v3.19.16 + v3.19.22)**: MCP-адаптер + внешние серверы (`external.py`: stdio + HTTP/SSE, health, секреты через secrets-модуль, SSRF-guard), R-077/R-078. См. `docs/MCP_INTEGRATION.md`.
- **core/providers_profile.py (v3.19.22, lane17 LOCAL-CORE, R-069..R-071)**: единый профиль провайдеров (single source of truth для `agent_engine.PROVIDER_PROTOCOL_META`, unification AI-02), политика ADR-09 local-first (cloud — opt-in `allow_cloud`), probe/health локальных серверов (SSRF-guard `guards.validate_url`), TTFT-агрегаты из `core.obs`, VRAM/resources (claims, приоритеты screen>voice>agents>router через ResourceGovernor; `unsupported ≠ 0` по OBS-01).
- **core/model_registry.py (v3.19.22, lane17, R-072)**: модельный реестр (size/quant/last_used/purposes chat|vision|stt|tts|code) в `data/models/registry.json` (envelope STORAGE_CONTRACT §8.1, runtime в .gitignore); `touch()` из `agent_engine._record_run`; REST `/api/models/registry/*`, `/api/models/resources/*` в `api/routes_providers.py`; UI ModelsTab (редактор реестра + VRAM), ProvidersTab (LocalCorePanel + cloud opt-in toggle).
- **api/routes_project.py — cleanup v2 (v3.19.22, R-165)**: `POST /api/project/cleanup-v2/scan` (скан всего проекта incl. runtime-зоны: __pycache__, *.tmp, data/**/.backups, parked) и `/apply` (safe-delete → `project_archive/cleanup-<stamp>/`, восстановимо; критическое/важное/symlink не трогаются).
- **api/routes_screen.py — fix-backends (v3.19.22, R-164)**: `POST /api/screen/fix-backends` — pip install недостающих mss/pillow/pyautogui в текущий env + re-probe.
- **src/components/tabs/MDTab.tsx (v3.19.21–v3.19.24, R-163/R-168/R-169)**: раскладка «список документов слева — просмотр справа», дефолт README.md, размер шрифта inline на `.prose` (фикс), подсказки.
- **api/routes_system.py + src/services/api.ts (v3.19.23, R-168)**: `GET /api/docs/list` — динамический список всех MD-документов (корень + docs/, title из `# `, описание из первой строки, README.md первым) для MD-таба; фронт `listMdDocs()` со статичным fallback; `docs/ROADMAP.md` в UI помечен deprecated. R-169 (v3.19.24): кураторские описания (`_MD_LIST_DESC`) и порядок — важные первыми (`_MD_LIST_FEATURED`), аудиты `docs/AUDIT_*` в конце.
- **Анти-джиттер UI (v.3.10.0)**: периодические опросы переведены на `POLL_INTERVALS` (плагины 15 с, логи 10 с, Ollama 15 с, модели 30 с, патчи 15 с, ресурсы 10 с) с проверкой изменения данных перед `setstate` — страница больше не перерисовывается без реальных изменений; удалён секундный таймер часов в App.tsx, перерисовывавший всё дерево приложения; ошибки вкладки «Репозитории» стали липкими (sessionStorage, снимаются вручную). Главная причина полных перезагрузок страницы устранена: Vite-dev следил за всем проектом — служебные записи бэкенда (журнал активности плагинов `data/plugins/activity/*.jsonl` пишется при каждом exec capability, settings.json, agents.json, pipelines.json, patch/, backups/) вызывали full reload; в vite.config.js добавлен `server.watch.ignored`. Ошибка открытия репозитория теперь показывает реальный git-stderr вместо заготовки.
- **Документация (v.3.10.0)**: вся документация собрана в `docs/` (ARCHITECTURE, USER_GUIDE, NEW_FEATURES, CHANGELOG, PLUGIN_SYSTEM, PLUGIN_API_CONTRACT), в корне — только README.md; вкладка «Плагины» получила кнопку «Описание системы плагинов» (рендер `docs/PLUGIN_SYSTEM.md` через `GET /api/md/docs/...`).
- **src/components/tabs/RepositoriesTab.tsx (v.3.10.0 Model)**: вкладка «Репозитории» — открытие локального репозитория по пути, кнопка «Синхронизировать» (замена `sync.bat`: add → commit → pull --rebase → push, одно подтверждение WRITE через Capability Gateway), отдельные операции (fetch/pull/push/add/commit), история коммитов, ветки (создание/переключение с подтверждением), diff staged/unstaged, просмотр файла.
- **launcher.bat (v2.0 Watchdog)**: Циклический лаунчер, мониторит порты 8080/5173, убивает зависшие окна, предотвращает повторное открытие браузера при рестарте (`BROWSER_OPENED`) и обеспечивает автоматический перезапуск по `restart.flag`.

## Поток данных
- **Задачи ИИ и стриминг**: React (`useConsole.ts`) → Vite Proxy (`/api/task/stream` или `/api/task`) → FastAPI → `agent_engine.py` → локальные/облачные LLM API (SSE chunks + метрики `tok/s`, `TTFT`).
- **Провайдеры и модели**: React (`ProvidersTab.tsx`) → `POST /api/providers/ping` (параллельная проверка доступности через `ThreadPoolExecutor` каждые 5с) и `POST /api/providers/config` (сохранение URL, портов и ключей в `config.json`), а также `GET /api/{ollama|strata|lmstudio|bionic}/models` с фильтрацией `embed`-моделей.
- **Патчинг**: React (`usePatches.ts` сканирует `patch/` и `Загрузки`) → `POST /api/patches/apply` → `TX_LOCK` → per-file сверка SHA с диском → `resolve()` → Фаза 1: Валидация всех `operations` (включая `expected_sha`) → Фаза 2: Бэкап → Запись `.tmp` → `os.replace` → Проверка побайтового SHA-256 → Обновление `patch_manifest.json` → автоархивация и тихий рестарт при изменении `.py`.
- **Мониторинг ресурсов**: React (`Footer.tsx`) → `GET /api/system/resources` (опрос каждые 10с при реальном изменении метрик через `ctypes` / PowerShell) → отрисовка шкал заполнения `RAM` и `VRAM`.
- **Очистка**: React → `POST /api/project/scan` → FastAPI обход дерева файлов → MD5-хеширование → Эвристический анализ `get_cleanup_recommendation` → Возврат структурированного JSON с бейджами.
- **Перезапуск**: Кнопка в подвале или автотриггер после `.py`-патча → `POST /api/system/restart` → Создание `restart.flag` → Остановка процессов → `launcher.bat` видит флаг и перезапускает без открытия нового окна браузера.
- **Логи**: `/api/logs` возвращает последние 100 записей из глобального `LOG`.
- **Документация**: `/api/md/{name}` читает/пишет MD-файлы.
- **Статус**: `/api/status` возвращает состояние системы и готовность ядра.
- **Обновление приложения**: React `UpdateWizardTab` → `/api/updates/*` → `core/updater/manager.py` → проверенный HTTPS remote, Git backup ref, fast-forward, restore --index, условные pip/npm/build шаги. Не использует capability Repos Sync.
- **Валидация**: `validate()` проверяет `.py` через `ast.parse` и `.json` через `json.loads`.
- **Валидация TSX**: `check_ts()` вызывает локальный `typescript` через `tscheck.cjs` для проверки синтаксиса до записи.
- **Песочница путей**: `safe_path()` отклоняет `../` и абсолютные пути в операциях и файловых эндпоинтах.
- **Байтовый SHA**: `sha_file()` вычисляет SHA-256 файла по байтам для детекта изменений и `expected_sha`.

## Механизмы безопасности и надёжности
- **Universal AI-Guardian**: Валидация `ast.parse` для Python, `json.loads` для JSON и `typescript` для TSX перед любой записью.
- **Двухфазный атомарный коммит**: Гарантия «всё или ничего» при мультифайловых патчах. Фаза 1 валидирует все файлы до записи; Фаза 2 пишет и проверяет контрольные суммы.
- **Замок транзакций** (`TX_LOCK`): одна транзакция одновременно, защита от двойного клика (B12, B24).
- **Детект устаревшего кода** (per-file SHA): `expected_sha` в операции + повторная сверка SHA-256 каждого целевого файла с диском между расчётом и записью; если файл изменён вне панели — весь патч отказывается с ошибкой «Код на диске изменился вне панели (stale target_file)» (B19, B21).
- **Накопление операций** (кэш в `compute_ops`): Последовательные операции над одним файлом складываются корректно, а не перезаписывают друг друга (B18).
- **Дедупликация записей**: В `apply_patch` операции дедуплицируются по файлу перед фазой записи.
- **Идемпотентность `search_and_replace`**: Если замена уже применена, операция возвращает содержимое без изменений (B17).
- **1 бэкап + ротация 10**: Вместо тройного бэкапа (`_verified.bak` + `_LATEST.bak`). Имена по относительному пути с микросекундами (`src__App.tsx_<ts>.bak`) (B6, B16).
- **Автооткат**: При несовпадении контрольной суммы после записи система восстанавливает файлы из бэкапов. `written.append()` до проверки суммы гарантирует откат сбойного файла (B7).
- **Песочница путей**: `safe_path()` отклоняет `../` и абсолютные пути (B9).
- **Байтовый SHA-256**: Контрольная сумма считается по байтам, файлы сохраняются с исходным типом переносов строк (B11).
- **Ротация манифеста**: Последние 100 записей `applied` / 500 записей `history` (B14).
- **300+ тестов**: `python -m pytest tests` покрывает все критические дефекты движка (B1–B44), включая security-регрессы (path traversal, tampered-бэкап, дубликаты `patch_id`, мусорные diff).

## Известные ограничения и долги
- **CORS/host**: Закрыто в 3.5.3 — только localhost, `127.0.0.1`.
- **`expected_sha` поддерживается движком, но не генерируется в UI**: Поле можно задать вручную в операции, но панель его автоматически не передаёт.
- **Документация**: актуализирована в `v.3.9.0 Model` (26.11.2026) — отражены новые провайдеры, объединённая вкладка «Провайдеры», SSE-стриминг и обновлённый UI.
- **Декомпозиция**: движок патчей вынесен в `patch_engine.py` (3.5.3), REST-слой `main.py` — в `api/routes_*.py` (3.14.0); `App.tsx` остаётся основным контейнером состояния.
- **CI**: Добавлен в `.github/workflows/ci.yml` (`pytest` + `tsc` + `vite build`).
- **`sync.bat`**: отчёт о последнем merged PR требует установленного `gh` CLI — есть fallback на `git log` (PR #17, #19).
