# HANDOFF — передача работы над drmAIcu (для нового исполнителя)

**Обязательная первая точка входа:** [ROADMAP_CONSOLIDATED.md](ROADMAP_CONSOLIDATED.md) (выполненные фазы — в [ROADMAP_ARCHIVE.md](ROADMAP_ARCHIVE.md)) — единый актуальный план разработки для каждого AI-агента и человека. Сначала прочитать ROADMAP_CONSOLIDATED и выбрать следующий ID задачи, затем этот HANDOFF и профильные контракты. Обновлять ROADMAP_CONSOLIDATED после каждого рабочего инкремента. Исторические заметки ниже не заменяют актуальную очередь.

**Актуально для:** v4.1.10 Vision · 30.11.2026 · PR #10–#195 (включая draft PR #99 — lane2, issue #96) смержены · исторические правила и ограничения передачи работы.

**Изменение политики (решение заказчика, 26.11.2026):** repos.sync — auto, Sync выполняется одной кнопкой без подтверждения WRITE (allowlist AUTO_CONFIRMED_CAPABILITIES в core/plugins/api.py); остальные WRITE — по-прежнему confirm.

---

## 0.0 v4.0.0–v4.0.1 — Vision 4.x complete (29–30.11.2026, PR #164–#195)
- **v4.0.0 (29.11.2026, major 3.19.30→4.0.0)**: волны 5–8 (lane24–lane47, PR #164–#195, CI green): локальный голос (R-082/R-084/R-107/R-108), llama.cpp (R-073), model manager/bench/VRAM (R-095/R-097/R-098), privacy mode (R-099), context+RAG (R-113/R-115), unified router + policy (R-096/R-118), vibe self-check + pipeline (R-092/R-111), память/пресеты/алерты (R-119/R-122/R-123), домены §9.2 (R-117..R-126), deny-by-default (R-147), DoD-аудит (R-137..R-146 → `docs/DOD_AUDIT.md`).
- **v4.0.1 (30.11.2026)**: owner decisions §12.3 — `GET /api/providers/availability` (cloud ключи bool+квоты, local_engines + llamacpp modes), RU-only voice (`language=ru` clamp), llamacpp `engine_modes()`; PR #186 — LINT-01 pyflakes-gate + dead-code cleanup; `tests/test_owner_decisions.py` (4).
- **Документация актуализирована 30.11.2026**: README/ARCHITECTURE/USER_GUIDE/NEW_FEATURES/HANDOFF → v4.0.1; ROADMAP_CONSOLIDATED ред. 1.1 + новый §9.4 (дальнейший план v4.1+, R-171..R-182); CHANGELOG секция v4.0.1; ROADMAP.md — deprecation-notice. **Следующий агент: начать с ROADMAP_CONSOLIDATED, §9.4.**

## 0.1 v3.19.22 — UX wave 2 (R-163..R-167)

- **MD-таб (R-163):** список документов слева (имя + описание), текст справа; по умолчанию открыт README.md; размер шрифта A−/A+ и select, применяется inline прямо к `.prose` (раньше класс `.prose` перебивал — фикс); подсказки подсказками и title.
- **Экран (R-164):** при отсутствии backend'а захвата (mss/PIL/pyautogui, «No module named …») в шапке статусов появляется кнопка «🔧 Решить проблему» → `POST /api/screen/fix-backends` (pip install в текущий env + re-probe). Tesseract — системный бинарник, ставится отдельно.
- **Файлы (R-165):** «Режим очистки» — интеллектуальный скан v2 (`POST /api/project/cleanup-v2/scan`): видит и runtime-зоны (__pycache__, *.pyc, *.tmp, .vite, data/** включая .backups и parked-файлы апдейтера); безопасное удаляется в `project_archive/cleanup-<stamp>/` (восстановимо), спорное — на review. Критические/важные/symlink не трогаются.
- **Документация (R-166):** выполненные фазы вынесены из ROADMAP_CONSOLIDATED в [ROADMAP_ARCHIVE.md](ROADMAP_ARCHIVE.md); в ROADMAP_CONSOLIDATED остался актуальный план (§8–§9, R-065, §3.13).
- **UI (R-167):** 3 варианта редизайна интерфейса изображениями — [UI_PROPOSALS.md](UI_PROPOSALS.md) + `docs/ui-proposals/*.svg`.

## 0.2 v3.19.23 — локальный патч: MD-таб, динамический список документов (R-168)

- **MD-таб (R-168):** список документов динамический — `GET /api/docs/list` отдаёт все `*.md` из корня и `docs/` (title из первого `# `, описание из первой непустой строки, README.md первым); фронт грузит его через `listMdDocs()` (`src/services/api.ts`), статичный `mdFiles` — только fallback. `docs/ROADMAP.md` в списке помечен «устарел» (актуальный план — ROADMAP_CONSOLIDATED.md, архив — ROADMAP_ARCHIVE.md) и убран из статичного списка.
- **HANDOFF:** ссылки на старый `docs/ROADMAP.md` заменены на `ROADMAP_CONSOLIDATED.md` (+ упоминание `ROADMAP_ARCHIVE.md`); сам файл `docs/ROADMAP.md` остаётся в репо (его читает AI-04 bootstrap).

## 0.3 v3.19.24 — MD-таб: порядок и описания документов (R-169)

- **MD-таб (R-169):** на кнопках снова имя файла + короткое описание; важные документы первыми (`README.md`, `ROADMAP_CONSOLIDATED.md`, `ROADMAP_ARCHIVE.md`, `HANDOFF.md`, `ARCHITECTURE.md`, `USER_GUIDE.md`, `CHANGELOG.md`, `NEW_FEATURES.md`), аудиты `docs/AUDIT_*` — в конце; кураторские описания — в `_MD_LIST_DESC` в `api/routes_system.py` (`GET /api/docs/list`).

## 0.4 v3.19.25 — фикс мастера обновлений (R-170 / UPD-08)

- **Update Wizard:** при «Входящая синхронизация» без входящих обновлений (CHECKED, behind=0) шаг 2 больше не «Выполняется…» навсегда — `updateSteps(state, nothingToApply)` в `src/components/tabs/updatePresentation.ts`; хук передаёт `nothingToApply = state==="CHECKED" && behind===0` (`useUpdateWizard.ts`).

## 0.5 v3.19.26 — волна 4 смержена (lane19–lane23, PR #149–#153)

- §8.6 DONE: R-090 (quota-аудит), R-091 (fallback-цепочка), R-093 (роутинг по типу задачи), R-094 (метрики vibe-циклов). §8.5 DONE: R-087 (UIA-first действия), R-088 (guardrails), R-089 (READ-контекст экрана).
- При merge нескольких lane: `docs/CHANGELOG.md`/`ROADMAP_CONSOLIDATED.md`/MD-доки — union-resolve; `src/types/index.ts`, `ScreenTab.tsx`, `api/routes_screen_auto.py` — ручной union (проверять `npm run typecheck` после каждого merge).

## 0.6 v3.19.27 — roadmap triage (решения владельца)

- **Волна 5**: R-082 (intent), R-084 (диалог/wake word), R-092 (vibe self-check) — решение «точно делаем».
- **Волна 6**: R-073, R-095, R-107..109, R-097..099, R-113/115, R-134..136.
- **Позже**: R-065 (DEFERRED, ADR-08), R-111/122/123, R-117..147, R-127..133. §9 покрытые — COVERED, §9.3 вынесена в ROADMAP_ARCHIVE.md. Полный протокол — §3.17 ROADMAP_CONSOLIDATED.

## 1. Что это за проект

- drmAIcu — локальная панель «Universal AI-Guardian»: FastAPI (через NiceGUI `app`) + PATCHMASTER (`patch_engine.py`, двухфазные атомарные транзакции патчей) + AI-движок (`agent_engine.py`) на бэкенде; REST-слой разнесён по доменам в `api/` (`routes_system`, `routes_agents`, `routes_providers`, `routes_patches`, `routes_project`, общие зависимости — `api/shared.py`); React 18 + Vite + Tailwind 4 на фронтенде (`src/`).
- Система плагинов v1.0 (`core/plugins/`) + встроенный плагин Репозитории (`plugins/repos/`): работа с локальными git-репозиториями (status/diff/commit/push/pull --rebase/sync/rebase-recovery) через Capability Gateway с подтверждениями.
- Заказчик работает на Windows, проект лежит в облачной папке `G:\Mega\git\drmAIcu` — это источник половины специфических багов (см. §7).

## 2. Как запустить и проверить

- Полный запуск: `launcher.bat` (watchdog: Python Core на :8080 + Vite dev на :5173 + браузер). Только бэкенд: `python main.py`.
- Тесты бэкенда: `python -m pytest tests -q` (на 3.17.0 — 335 passed, 1 skipped).
- Фронтенд: `npx tsc --noEmit` (typecheck), `npm run build` (сборка). CI гоняет pytest на ubuntu-latest **и** windows-latest + typecheck/build — см. `.github/workflows/ci.yml`.
- Версия в шапке UI приходит из `GET /api/version` (значение `version.py`); после обновления у заказчика **обязателен** `npm run build`, иначе он видит старую сборку.

## 3. Замороженные правила (НЕ НАРУШАТЬ)

- **PATCHMASTER — единственный путь применения AI-правок исходников.** Плагин Репозитории не имеет права писать исходники или вызывать `apply_patch` (это покрыто контрактными тестами). Не «упрощайте» это.
- **Политика Plugin System v1.0 заморожена:** READ-операции — автоматически; WRITE (push/commit/pull/sync) — подтверждение на каждое действие; CRITICAL — отдельное подтверждение; автономного режима НЕТ; минимальную политику плагин ослаблять не может. Single-use токены подтверждений (TTL 15 мин, привязка к params-hash).
- Git CLI — **только** через `plugins/repos/git_service.py` (allowlist `GIT_COMMANDS`, args списком, `shell=False`, таймауты). Никаких shell-строк.
- Ошибки — всегда видимые, персистентные (не исчезающие плашки), с текстом «Путь исправления: …». Плашка, исчезающая через полсекунды — считайте багом.
- «Не придумывай ничего. Не пытайся обмануть. Только реальный рабочий код!» — никаких заглушек, выданных за готовое. Проверено = запущено локально (pytest/tsc/build/e2e), а не «должно работать».
- Документация обновляется **каждый коммит** (см. §4). В корне — только README.md, остальная документация в `docs/`.

## 4. Версионирование — чек-лист на каждый релиз (заказчик требует неукоснительно)

1. `version.py` — единственный источник (`VERSION = 'x.y.z'`); `package.json` синхронно.
2. UI-шапка берёт версию из `/api/version` → проп `version` в `Header.tsx`; хардкоды вида `v.3.6.1` в коде запрещены (контракт-тест следит).
3. Строка 3 заголовков README.md / docs/USER_GUIDE.md / docs/ARCHITECTURE.md: `**Версия X.Y.Z Model** · Обновлено: ДД.ММ.ГГГГ · … · PR #10–#NN и патчи 144–162` (расширять диапазон PR по факту мержа).
4. `docs/CHANGELOG.md` — новая секция сверху: `## vX.Y.Z Model (Текущая) — ДД.ММ.ГГГГ`, у предыдущей снять пометку «(Текущая)». **Файл CRLF** — править только скриптом с `newline=''`, иначе получите +600/-600 дифф.
5. Патч-версия для мелких фиксов, минор — для фич. Бампать в том же PR, что и изменения.

## 5. Текущее состояние (26.11.2026)

- 3.17.0: консолидация незаложенного security-hardening (PATCHMASTER crash-journal recovery, Repos Sync advisory-блокировки и redaction credentials, Plugin Resource Governor + lifecycle worker + browser-origin guard, STORAGE_CONTRACT.md) из PR #54 и UI-клинап Обзора из PR #59; починены тесты после REST-рефакторинга api/; fix: refresh_hints терялись после Sync.
- 3.16.1: из Обзора вкладки Репозитории убраны блоки «Отдельные операции» и «Просмотр файла» (решение заказчика; backend-capabilities не тронуты).
- 3.16.0: Sync без подтверждения WRITE (решение заказчика): allowlist AUTO_CONFIRMED_CAPABILITIES в core/plugins/api.py — только (repos, repos.sync); UI-тексты и тесты обновлены (test_sync_no_confirmation.py).
- 3.15.0: repos.sync возвращает refresh_hints и pulled_files — панель «✅ Актуально» честно подсказывает, что sync.bat раньше делал сам: npm install при изменении package.json/package-lock.json, npm run build/перезапуск при изменениях src/, перезапуск панели при .py; команды автоматически не запускаются (замороженная политика WRITE-only-through-gateway), тесты tests/test_sync_refresh_hints.py.
- v.3.14.0: REST-слой `main.py` декомпозирован в `api/` — `routes_system` (статус/версия/логи/ресурсы/md/рестарт), `routes_agents` (task/agents/pipelines/context), `routes_providers` (модели/ping/config), `routes_patches` (обёртка PATCHMASTER), `routes_project` (скан/очистка/архив/история), общие зависимости — `api/shared.py`. `main.py` — точка сборки (CORS, монтаж роутеров, UI); `/api/patches/verify-108` теперь проверяет конвейер и в `api/routes_patches.py`. Поведение эндпоинтов не менялось (код перенесён 1:1); попутно исправлен паттерн classify_file для одноразовых `*_*.py`-скриптов и цифры тестов в README/ARCHITECTURE (88 → 300+).
- Недавно сделано: панель «✅ Актуально: локальная копия = GitHub» после Sync (pulled_count + список коммитов с remote); WinError 5 resilience (retry 20×1с ≈16с, registry живёт в памяти при заблокированном файле, `data_warnings` в `/api/plugins` + health + янтарный баннер в Плагинах); fail-fast самопроверка плагина Репозитории при разноверсионных файлах (v1.2.1); версия в шапке из `/api/version` (PR #50).
- Открытых PR нет. Локальные черновые ветки `vibe/docs-ux-9018bf`, `vibe/github-manager-9018bf` — старьё, не мержить без ревизии.
- Данные плагинов: `data/plugins/` (registry/permissions/confirmations/state/secrets/activity) — в .gitignore.

## 6. Исторический роадмап (не активная очередь)

Актуальные приоритеты, порядок этапов и критерии приёмки — только в [ROADMAP_CONSOLIDATED.md](ROADMAP_CONSOLIDATED.md). Ниже сохранены прежние этапы и решения заказчика для контекста; не начинать их по этому списку без сверки с ROADMAP_CONSOLIDATED.

- **Этап 8**: структурированные действия AI Engine через Capability Gateway (AI запрашивает операции, WRITE — через подтверждения, PATCHMASTER — для правок кода).
- **Этап 9**: аудит/приёмка спеки v1.0 (пройтись по docs/PLUGIN_API_CONTRACT.md и docs/PLUGIN_SYSTEM.md пункт в пункт).
- **Этап 6 (PR/Issues-менеджеры) — заблокировано решением заказчика**: GitHub App отклонён («мне не нужно приложение, мне нужна работа с репозиторием кода»), PAT не обсуждался. НЕ ПРЕДЛАГАТЬ СНОВА. Локальный git через плагин Репозитории — согласованный путь.
- Идеи-бэклог: startup self-check записи в `data/plugins/` при старте панели (баннер до поломки); автосборка фронта в launcher.bat при обновлении.

## 7. Грабли (грабят больно, читайте до старта)

- **Mega/облако держит файлы** ([WinError 5]): заказчик 2 раза ловил смерть плагина из-за этого. Уже сделано: retry ~16с, деградация в памяти + баннер, fail-fast при разноверсионных файлах. Заказчику советовать: пауза синхронизации на время обновлений, `data/` в исключения облака, после каждого обновления — `npm run build` и перезапуск.
- **Частичный git pull** в облачной папке оставляет разноверсионные файлы (симптом: `capability_failed ... has no attribute ...`). Лечение: пауза облака → git pull → удалить `__pycache__` в `plugins/repos` и `core/plugins` → рестарт.
- `docs/CHANGELOG.md` — **CRLF**, править только python-скриптом с `newline=''`.
- Тест `tests/test_docs_hygiene.py` запрещает ручные переносы строк внутри абзацев документации — пишите абзацы/буллеты **одной длинной строкой**.
- Инструменты правки файлов могут падать на кириллице — используйте python-хередоки: `io.open(path, encoding='utf-8', newline='')` → replace → write.
- У заказчика однажды потребовалось `git config --global --add safe.directory G:/Mega/git` — упомянуто в docs; вспоминайте при ошибках «dubious ownership».
- UX-паттерн против «прыгающих» элементов: обновлять состояние только при реальном изменении (`setState(prev => sameJson(prev, next) ? prev : next)`) — применяется в хуках Footer/usePatches/usePlugins.
- Тест-паттерны: реальные git-репо через subprocess (`make_repo`), bare-remote для sync-флоу, `build_manager` (атрибут `base`), `grant_all` в test_repos_last_sync.py, monkeypatch для инъекций отказов, UI-контракты проверяют кириллические строки в .tsx.
- Ветка/PR: `vibe/<slug>-9018bf`, PR с title+body через файлы (heredoc), push ветки ДО создания PR; **main не пушим никогда, force — никогда**; заказчик мержит сам. НИКОГДА не пушить в ветку, не проверив, что её PR ещё открыт (однажды коммиты улетели в уже смерженный PR и потерялись — заказчик это воспринял как обман).
- После создания PR: сразу сообщить URL, предложить мониторинг CI, при падении — чинить в том же PR.

## 8. Стиль работы с заказчиком

- Общение на русском. Ошибки признавать сразу и прямо, без защитной позы (после каждого инцидента — что случилось, почему не поймали тесты, что изменено).
- Не обещать непроверенного. Каждый факт «готово» подкреплён выводом команды (pytest/tsc/build/e2e).
- Не задавать лишних вопросов — сначала прочитать этот файл, docs/, git log; спрашивать только при реальной развилке (2–4 конкретных варианта).
- Уведомления в UI — честные: что отправлено, что получено, текущий HEAD; «всё прошло» без деталей — считается обманом.

## 9. Как продолжать работу (пошагово)

1. Сначала прочитать docs/ROADMAP_CONSOLIDATED.md и выбрать следующий ID; затем этот файл + docs/ARCHITECTURE.md + docs/PLUGIN_API_CONTRACT.md + последние 10 записей docs/CHANGELOG.md. Сверить текущий HEAD, CI и статусы; после задачи обновить ROADMAP_CONSOLIDATED.
2. `git fetch && git checkout main && git pull` → `git checkout -b vibe/<slug>-9018bf`.
3. Изменения → pytest (`300+ passed`) → `npx tsc --noEmit` → `npm run build`.
4. Обновить версию+доки по чек-листу §4 → commit (сообщение в стиле репо, по-русски) → push → PR (title/body через файлы) → отчёт заказчику с URL.
5. CI зелёный → заказчик мержит → следующий этап роадмапа (§6).

Успехов. Правило одно: честный работающий код, видимые ошибки, актуальная документация.

Про режим «один запрос — одна законченная задача»
Согласен, это правильный режим, особенно при ограниченной квоте. Как это будет выглядеть с моей стороны:

Один запрос = одна задача = один PR с полным циклом: код → тесты → tsc/build → версия+доки → push → URL PR → статус CI. Без промежуточных вопросов, если нет реальной развилки.
Контекст не теряется: новый исполнитель (или я в новой сессии) стартует с docs/HANDOFF.md — там всё, включая то, о чём вас не нужно переспрашивать.
Каждый отчёт самодостаточен: что сделано, чем проверено, что мержить, что проверить у вас локально (пауза Mega → pull → npm run build).
Ваш следующий запрос может звучать просто: «Этап 8» — и я вернусь с готовым PR. Из открытого сейчас только одно: убедитесь, что у вас локально после мержа #52/#53 всё синхронизировано (v3.13.1 в шапке, ошибки repo_rebase_state ушли). Если что-то не так — первый и единственный запрос в новом режиме.

12:15am
укажи вообще всё что можешь передать своему "папке"в одно сообщение!

12:17am
Вот весь контекст одним сообщением — скопируйте целиком в новый чат (он же продублирован в docs/HANDOFF.md в репозитории, в репо читать надёжнее):

ПЕРЕДАЧА ДЕЛ: проект drmAIcu (dreamkinRU/drmAIcu), локально G:\Mega\git\drmAIcu на Windows, проект в облачной папке Mega.

Стек: Python 3.12 + FastAPI (через NiceGUI app) + PATCHMASTER (patch_engine.py, двухфазные атомарные патчи) + AI-движок (agent_engine.py); фронт React 18 + Vite + Tailwind 4 (src/); Система плагинов v1.0 (core/plugins/) + плагин Репозитории (plugins/repos/): локальный git (status/diff/commit/pull --rebase/push/sync/rebase-recovery) через Capability Gateway.

Состояние (26.11.2026): версия 3.13.1, 300 passed / 1 skipped, CI зелёный (pytest на ubuntu+windows + tsc/build). Смержены PR #10–#53, открытых нет. Последнее сделано: панель «✅ Актуально: локальная копия = GitHub» после Sync (pulled_count + список коммитов с remote); WinError 5 resilience (retry 20×1с ≈16с, registry живёт в памяти при заблокированном файле, data_warnings в /api/plugins + health + янтарный баннер в Плагинах); fail-fast самопроверка плагина Репозитории при разноверсионных файлах (v1.2.1); версия в шапке из GET /api/version (хардкоды запрещены, контракт-тест следит).

Замороженные правила (нарушать нельзя): PATCHMASTER — единственный путь применения AI-правок исходников; плагин Репозитории не пишет исходники и не вызывает apply_patch (контрактные тесты). Политика плагинов: READ — авто, WRITE — подтверждение на каждое действие, CRITICAL — отдельное, автономного режима нет, single-use токены подтверждений (TTL 15 мин, params-hash). Git CLI — только через git_service.py (allowlist, args списком, shell=False). Ошибки в UI — всегда видимые, персистентные, с «Путём исправления». «Не придумывай ничего. Не пытайся обмануть. Только реальный рабочий код!» — заглушек нет, «проверено» = реально запущено (pytest/tsc/build/e2e). Документация — каждый коммит; в корне только README.md.

Версионирование: version.py — единственный источник; синхронно package.json; шапка UI из /api/version; строка 3 заголовков README/USER_GUIDE/ARCHITECTURE: **Версия X.Y.Z Model** · Обновлено: ДД.ММ.ГГГГ · … · PR #10–#NN и патчи 144–162; CHANGELOG — новая секция сверху ## vX.Y.Z Model (Текущая) — дата, у предыдущей снять «(Текущая)»; патч-версия на фиксы, минор на фичи, бамп в том же PR.

Грабли: 1) Mega держит файлы → [WinError 5]: советовать паузу синхронизации на время обновлений, data/ в исключения облака, после обновления обязательно npm run build + перезапуск (иначе старая сборка в шапке). 2) Частичный git pull → разноверсионные файлы (симптом capability_failed ... has no attribute ...): пауза облака → git pull → удалить __pycache__ в plugins/repos и core/plugins → рестарт. 3) docs/CHANGELOG.md — CRLF, править только python-скриптом с newline=''. 4) Тест docs_hygiene запрещает переносы строк внутри абзацев — абзацы одной длинной строкой. 5) Инструменты правки падают на кириллице — python-хередоки с io.open(..., encoding='utf-8', newline=''). 6) При «dubious ownership» — git config --global --add safe.directory G:/Mega/git. 7) Анти-дрожание UI: setState(prev => sameJson(prev, next) ? prev : next). 8) Тест-паттерны: make_repo (subprocess), bare-remotes, build_manager (атрибут base), grant_all, monkeypatch для инъекций отказов, UI-контракты на кириллицу в .tsx. 9) Windows-CI не ловит файловые блокировки сам по себе — только fault-injection тесты (см. tests/test_persist_degrade.py).

Дисциплина git: ветка vibe/<slug>-9018bf, push ДО создания PR, PR через title/body-файлы (heredoc), main не пушим никогда, force никогда, заказчик мержит сам. НИКОГДА не пушить в ветку, не проверив, что её PR ещё открыт (однажды коммиты улетели в уже смерженный PR — заказчик воспринял как обман). После создания PR: сразу URL + мониторинг CI + чинить падения в том же PR.

Роадмап: Этап 8 — структурированные действия AI Engine через Capability Gateway (WRITE через подтверждения, код — через PATCHMASTER); Этап 9 — аудит/приёмка спеки v1.0 по docs/PLUGIN_API_CONTRACT.md и docs/PLUGIN_SYSTEM.md пункт в пункт. Этап 6 (PR/Issues) ЗАБЛОКИРОВАН решением заказчика: GitHub App отклонён («мне не нужно приложение, мне нужна работа с репозиторием кода») — НЕ ПРЕДЛАГАТЬ СНОВА; путь — локальный git через плагин Репозитории. Бэклог: startup self-check записи в data/plugins/ при старте панели; автосборка фронта в launcher.bat.

Стиль общения: по-русски; ошибки признавать сразу и прямо, без защитной позы (что случилось → почему не поймали тесты → что изменено); ничего не обещать непроверенного, каждый факт «готово» подкреплён выводом команды; не задавать лишних вопросов — сначала читать docs/HANDOFF.md, docs/ и git log; спрашивать только при реальной развилке (2–4 конкретных варианта). Режим работы: один запрос = одна законченная задача = один PR, отчёт самодостаточен (что сделано, чем проверено, что мержить, что проверить локально). Первым делом читать docs/HANDOFF.md — он каноничен и обновляется при изменениях.
