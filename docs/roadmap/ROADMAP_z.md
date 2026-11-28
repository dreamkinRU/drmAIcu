# drmAIcu — единый инженерный план развития

> **Редакция плана:** 3.0 umbrella · 28.11.2026 · Дополнение к редакции 1.6 (27.11.2026), НЕ замена.
> Append-only контракт соблюдён: legacy §0-§11 сохранены без правок содержимого; добавлены §12-§21, новые ID в пространствах `VOICE-*` / `SKILL-*` / `MCP-*` / `SCREEN-*` / `LLM-ROUTER-*` / `VIBE-*` / `AGENT-*` / `SANDBOX-*` / `MKT-*` / `AUTO-*`, и три точечные вставки (§0 указатель на Vision 4.x, §9 строки ADR-09..16, §10 строка журнала VISION-3.0-INIT). ADR-01..08 не отменяются.

**Базовая версия продукта:** 3.19.8 Model (кандидат) · **HEAD:** `caddada2a6d43d1e5d04b47016ee815da15e5299` · **Репозиторий:** dreamkinRU/drmAIcu

**Следующая задача (legacy Phase A):** приёмка UPD-01 в общем PR #74, затем UPD-03 и оставшаяся часть CI-03.
**Следующая задача (Vision 4.x):** после завершения PLUG-01 и AI-01 Phase A — открыть VOICE-01 (Hybrid ASR stack) как первую задачу Phase B.

## Навигация по редакции 3.0

- **Phase A — Stabilization & Hardening** (§0-§11, legacy 1.6 сохранён без правок): UPD-*, CI-*, PATCH-*, STORE-*, SEC-*, PLUG-*, AI-*, UI-*, OBS-*, OPS-*, DEP-*, DOC-*, ADR-01..08.
- **§12. Vision 4.x — стратегический зонт**: принципы local-first, целевое состояние, 5 фаз A-E по кварталам 2027-2028.
- **§13. Phase B — Voice + Skills + MCP Foundation** (Q1-Q2 2027): VOICE-01..05, SKILL-01..04, MCP-01..04.
- **§14. Phase C — Computer Use + Vibe Coding Router** (Q3-Q4 2027): SCREEN-01..04, LLM-ROUTER-01..04, VIBE-01..03.
- **§15. Phase D — Multi-Agent + OS Sandbox** (Q1-Q2 2028): AGENT-01..03, SANDBOX-01..02.
- **§16. Phase E — Marketplace + Autonomous Loop** (Q3-Q4 2028): MKT-01..02, AUTO-01..02.
- **§17. Новые архитектурные решения ADR-09..16**: обоснования, риски, owner, дата, статус.
- **§18. Метрики и наблюдаемость нового поколения**: 10 ключевых метрик, цели по фазам.
- **§19. Совместимость с контрактами Phase A**: гарантии неизменности PATCHMASTER, Plugin System v1.2, Capability Gateway, browser-origin guard, ADR-01..08.
- **§20. Definition of Done для Vision 4.x ID** (расширение legacy §10 DoD).
- **§21. Журнал передачи — Vision 4.x** (продолжение legacy §10 журнала).

---

# Phase A — Stabilization & Hardening (legacy редакция 1.6, сохранено без правок содержимого)

## Актуальная сверка main на 27.11.2026 (редакция 1.6)

Эта сверка основана на GitHub main HEAD `31068c0c2883c993da995bedcc00fbaa0e269f79` (merge PR #72), `version.py` = `3.19.7`, README и описаниях PR. Это состояние репозитория, а не подтверждение локальной приёмки на Windows/MEGA. PR #71 (UPD-05, CI-01 и часть CI-03) уже присутствует в базовой линии main через последующие изменения; повторно переносить его старый патч 174 нельзя. PR #74 объединяет актуальную реализацию UPD-01 из PR #73 с уже имеющимися изменениями PR #71 и запускает полный CI на общем HEAD.

**Актуальные статусы:** PR #69–#72 уже отражены в main; функциональность UPD-05/CI-01 из PR #71 входит в базовую линию и не дублируется. Общий PR #74 содержит UPD-01 (3.19.8), основанный на изменениях #73, плюс полную повторную проверку CI на текущей базе. Windows/MEGA smoke и пользовательская приёмка остаются отдельными, если не подтверждены владельцем.

**Следующая задача:** принять общий PR #74 по UPD-01 и полному CI. Затем UPD-03 (единая история обновлений и патчей) и оставшаяся часть CI-03 (адаптивный выбор тестов/полный gate). Локальные проверки, которые не были фактически запущены, остаются NOT RUN.

## 0. Обязательная точка входа для каждого агента

Прочитай этот файл целиком ПЕРЕД анализом задачи, изменением кода или предложением архитектуры. Затем прочитай `docs/HANDOFF.md` (правила и ограничения), `docs/ARCHITECTURE.md` (карта системы), последние записи `docs/CHANGELOG.md`, профильный контракт и реальные исходники. ROADMAP — единственный оперативный список приоритетов, а не замена контрактов безопасности. При противоречии не ослабляй защиту: зафиксируй расхождение и проверь решение владельца и реализацию. Не начинай работу с нуля и не повторяй закрытые задачи без новых доказательств.

Перед изменениями сверяй версию, ветку, HEAD, статус рабочего дерева, открытые PR и актуальную редакцию ROADMAP. Если данные расходятся, не перезаписывай чужую работу. Используй стабильные ID задач из этого файла. После каждого рабочего инкремента обновляй статус, доказательства, ограничения и следующий шаг В ЭТОМ ЖЕ файле и в том же наборе изменений. Не создавай конкурирующие планы в других MD. История чата не является источником истины.

### Неприкосновенные правила

- PATCHMASTER — единственный путь применения AI-правок исходников; Repos Plugin не пишет исходники и не вызывает apply_patch. Не обходить через прямую запись GitHub API, shell или MD API.
- READ автоматически; WRITE с подтверждением; CRITICAL с отдельным подтверждением. Единственное ранее согласованное исключение — `repos.sync` (auto), не расширять. Автономного режима нет. Токены подтверждения single-use, TTL 15 мин, привязка к параметрам.
- Repos Git CLI — через `plugins/repos/git_service.py`, allowlist, argv, shell=False и таймауты. Update Manager остаётся отдельным ограниченным механизмом fast-forward, не смешивать с Sync.
- Не выполнять force push, reset --hard, удаление recovery refs или чужих процессов. Не мержить PR самостоятельно; штатная локальная синхронизация владельцем — отдельный согласованный workflow. Не публиковать секреты, локальные журналы или персональные данные.
- Никаких заглушек, фальшивых тестов, выдуманных метрик или безусловного зелёного статуса. Ошибки видимы, сохраняются и содержат путь исправления. Непроверенное явно обозначать.
- Один инкремент — одна связная задача, минимальный diff, проверка регрессий, документация и передача. Не переписывать работающие подсистемы ради эстетики. Изменение политики безопасности, разрушительная миграция, новый внешний сервис — только после решения владельца.



---

### Vision 4.x — указатель для нового агента (редакция 3.0 umbrella)

Сверху этого файла в редакции 3.0 добавлен umbrella-раздел Vision 4.x (§12) с долгосрочным планом на 24 месяца (2027-2028): локальный-первичный AI-Guardian, голосовой интерфейс (ASR + TTS local-first), markdown-first skills над Plugin System v1.2, MCP bidirectional integration, OS automation + local VLM для Computer Use, capability-aware vibe-coding router с failover chain local → cloud free-tier → cloud paid. Новые ID — в пространствах `VOICE-*` / `SKILL-*` / `MCP-*` / `SCREEN-*` / `LLM-ROUTER-*` / `VIBE-*` / `AGENT-*` / `SANDBOX-*` / `MKT-*` / `AUTO-*`; они открываются только после завершения соответствующих задач Phase A: PLUG-01 → SKILL-*, AI-01 → VIBE-*, AI-02 → LLM-ROUTER-*, AI-03 → AGENT-*. Существующие разделы §1-§11 сохранены без правок; ADR-01..08 не отменяются; sync-исключение `repos.sync` НЕ расширяется на новые ID. До открытия Phase B задач выполнять актуальную очередь Phase A из §2. Подробности — см. §12-§21 ниже.

## 1. Базовое состояние и доказательства

| Подсистема | Что имеется | Основание и границы |
|---|---|---|
| Версия | 3.19.7 в main; PR #72 включён | Проверено 27.11.2026: main `31068c0c2883c993da995bedcc00fbaa0e269f79` — merge PR #72; `version.py` = `3.19.7`. Не переносить CI-статусы старого SHA на HEAD без проверки Actions. |
| Обновление | Три этапа, backup ref/bundle, fast-forward, восстановление индекса, journal, история, restart health | Код и UPDATE_MANAGER.md; пользователь показал COMPLETED перехода 3.19.1 → 3.19.2; это не универсальная приёмка всех сценариев |
| Диагностика | Очистка ANSI, переносы, предупреждения npm, русские подписи | updatePresentation.ts и тестовый файл на main; CI frontend прошёл typecheck/build, но не запускает эти 14 assertions |
| PATCHMASTER | Валидация, TX_LOCK, expected_sha, бэкапы, crash recovery, ротация | README, STORAGE_CONTRACT и выборочное чтение patch_engine.py; внешним читателям не обещать атомарность набора файлов |
| Репозитории | Git capabilities, Sync, preview, recovery, refresh_hints | HANDOFF и RepositoriesTab.tsx; не считать любой открытый репозиторий официальным drmAIcu |
| AI | Девять заявленных провайдеров, fast/judge, SSE, council/pipeline | README и список методов agent_engine.py; доступность моделей и качество ответов не проверены |
| Плагины | Gateway, lifecycle, workers, permissions, resource governor | Архитектура и контракты; не OS sandbox, не жёсткая CPU/RAM quota |
| UI/платформа | React 18, TS, Vite, Tailwind 4; Python/FastAPI/NiceGUI; штатный static frontend и supervisor | Документация, дерево файлов; Windows/MEGA — обязательная отдельная приёмка |

Статусы задач: OPEN (готова к работе), AUDIT (сначала собрать доказательства), DOING (указать исполнителя и scope), BLOCKED (причина), REVIEW (патч готов, не принят), DONE (проверено по критериям и указаны доказательства), DEFERRED (отложено решением). Приоритеты: P0 — риск потери данных/секретов или обхода полномочий; P1 — корректность и надёжность; P2 — поддерживаемость/UX; P3 — улучшение после стабилизации. Приоритет аудита не означает, что уязвимость уже обнаружена.

## 2. Очередь ближайших релизов (сверена с main 31068c0; сроки не обещаются)

| Порядок | ID | Задача | Приоритет | Статус на 27.11.2026 |
|---|---|---|---|---|
| 0 | UPD-01 | Отдельный read-model версий и свежести remote | P1 | REVIEW — общий PR #74; проверить полный CI и сценарии UPD-01 до принятия |
| 1 | UPD-03 | Единая история обновлений и PATCHMASTER | P2 | OPEN |
| 2 | CI-03 | Полный gate и adaptive CI | P2 | OPEN — отмена устаревших запусков и frontend regression tests уже в main; адаптивный выбор тестов отдельно |
| 3 | UPD-02 | Восстановление и диагностика Update Manager | P1 | AUDIT |
| 4 | STORE-01 | Инвентаризация legacy persistence и миграции по одному владельцу | P1 | AUDIT |
| 5 | PATCH-01 | Проверка итогового staged-кода и конкурентных записей PATCHMASTER | P1 | AUDIT |
| 6 | PATCH-02 | Stale preview, транзакции и UX | P1 | AUDIT |
| 7 | SEC-01 | Сквозной аудит локальных API, секретов и границ прав | P1 | AUDIT |
| 8 | PLUG-01 | Приёмка Plugin System v1.0 по контракту | P1 | AUDIT |
| 9 | AI-01 | Структурированные действия AI через Gateway | P1 | OPEN после PLUG-01 |
| 10 | AI-02 | Унификация транспорта LLM, SSE, отмены и метрик | P2 | AUDIT |
| 11 | UI-01 | Типизированное состояние и декомпозиция больших экранов | P2 | AUDIT |
| 12 | UI-02 | Единый язык диагностики и доступность | P2 | AUDIT |
| 13 | OBS-01 | Структурированные события и метрики | P2 | AUDIT |
| 14 | OPS-01 | Windows/MEGA, self-check и воспроизводимый запуск | P1 | AUDIT |
| 15 | DEP-01 | Управление зависимостями и поставкой | P2 | AUDIT |

**Уже отражено в main и не брать повторно без нового дефекта:** CI-00 (PR #68; исправление CRLF — проверить фактический CI на актуальном SHA), UPD-04/GIT-UX-01/DOC-01 (PR #69), PATCH-03/04/05/06 (PR #70), UPD-05/CI-01 и часть CI-03 (PR #71), OBS-02 (PR #72). Для каждого изменения отличать merge от локальной/Windows приёмки. DONE ставить только после проверки критериев на актуальном коде.

## 3. Подробный backlog: обновление и Git

### UPD-01 — текущая версия GitHub отдельно от истории (P1, OPEN)

**Подтверждённый дефект UX:** `core/updater/manager.py:state()` возвращает актуальные running_version и (при наличии remote_head) installed_version, но target_version берёт из журнала предыдущей операции. `check()` записывает target_version после fetch. `UpdateWizardTab.tsx` отображает эти поля вместе, поэтому после Sync показано 3.19.3 / 3.19.3 / 3.19.2 при COMPLETED. В `src/App.tsx` мастер монтируется при выборе вкладки; `RepositoriesTab.tsx` имеет отдельный syncResult. Не считать текущую версию GitHub известной без факта свежего fetch.

**Решение:** отдельный read-model для запущенной версии, Git HEAD, локально изменённого version.py (если нужно), последней подтверждённой remote версии и времени её проверки; исторический target_version остаётся неизменным. При успешном Sync именно официального репозитория инвалидировать remote snapshot и инициировать безопасную повторную проверку либо явно предложить её; не перезаписывать активный план и не делать fetch для чужих репозиториев. Протокол refresh должен выдерживать offline, ошибки fetch, гонки, ahead/behind/diverged, одинаковую версию при разных SHA и отсутствие upstream. Не определять актуальность только semver.

**Приёмка:** старт без журнала; старый COMPLETED; локальный патч без commit; commit без push; успешный push; неуспешный push; чужой репозиторий; offline; новый remote commit; равные версии при разных HEAD; активный RESTART_REQUIRED; неизменность исторического отчёта. UI показывает источник и свежесть данных, а не ложное «доступно». Проверить 3.19.3 → 3.19.4 на Windows и отсутствие повторных fetch в бесконечном polling.

### UPD-02 — завершение и восстановление (P1, AUDIT)

Проверить `core/updater/manager.py`, `api/routes_updates.py`, `launcher_supervisor.py`, `frontend_server.py`: журнал, lock, восстановление после каждого прерывания, restart identity, фактическую версию статического frontend, повтор только неуспешных environment steps, сохранение диагностических ошибок после refresh, отсутствие зависаний при read-model. В 3.19.3 screenshot ещё показывал английский COMPLETED; код main уже использует updateStateLabel — проверить свежесть static snapshot, не считать исправление сломанным без воспроизведения. Тестировать повреждённый journal, оставшийся tmp, PID reuse, неуспешный запуск, Windows EPERM/EBUSY, старый watchdog. Не придумывать отсутствующие timestamps и не обещать rollback side effects npm/pip. Приёмка: сохранность исходных данных, корректное состояние recovery, явное сообщение причины, новый API и frontend подтверждены независимо.

### GIT-01 — достоверность Sync и планов (P1, AUDIT)

Проверить `plugins/repos/repos_service.py`, `git_service.py`, `RepositoriesTab.tsx`: race между preview и staging, внешние writers, advisory locks, branch/upstream identity, результат после push, refresh_hints, redaction, rebase recovery. Уже реализованные защиты не дублировать. Сценарии с реальными bare remote: отказ push, diverged, конфликт, untracked/binary, смена файла между шагами, чужой repo. Приёмка: ложный success невозможен, неподтверждённые изменения не уходят, ошибки не исчезают, не используется force. Исключение auto-sync не расширять.

## 4. PATCHMASTER и хранилища

### PATCH-01 — проверка итогового состояния (P1, AUDIT)

В просмотренном `patch_engine.py` check_ts_full() вызывается до записи целевых файлов; необходимо проверить, видит ли полная проверка именно кандидатный multi-file snapshot, а не только старое дерево. Синтаксическая проверка каждого файла не заменяет проверку межфайловых типов. Исследовать изолированный staging/overlay с ограниченным ресурсом; не применять непроверенный патч в основное дерево. Тест: исходный проект проходит tsc, патч синтаксически корректен, но ломает типы между файлами — preview/apply обязан отказать до изменения исходников; совместимое multi-file изменение проходит. Отдельно проверить rollback, Windows CRLF и UNAVAILABLE.

### PATCH-02 — stale preview, транзакции и UX (P1, AUDIT)

Проверить передачу expected_sha из UI, snapshot ID, гонки между preview/apply и другими процессами, область TX_LOCK, восстановление journal/backup и ротацию с учётом pending recovery. Прочитать STORAGE_CONTRACT: внешние readers не получают атомарную видимость нескольких файлов. Не менять формат манифеста без миграции. Приёмка: fault injection на каждом durable boundary, отказ при stale, tampered, неизвестной схеме, повторном ID; восстановление не теряет оригинал; отчёт различает preview, validation, applied, recovered.

### STORE-01 — долговечность данных (P1, AUDIT)

Инвентаризировать `patch_manifest.json`, journal, `data/plugins/registry.json`, permissions, confirmations, settings/state/secrets/activity, provider config, agents/pipelines, project history и updater journal. В STORAGE_CONTRACT задокументированы legacy-долги; проверить фактический статус каждого до миграции. Для каждого записать владельца, схему, атомарность, fsync, ошибки, retention, конкурентный доступ, backup и секретность. Мигрировать по одному хранилищу: legacy reader → snapshot → schema validation → atomic replace → recovery. Unknown schema — fail closed; corrupted/unavailable не равны empty. Проверки: прерывания, replace fail, unknown schema, параллельная запись, restart, деградация и видимая ошибка. Не внедрять общую БД без измеренной необходимости и плана миграции.

### FILE-01 — безопасность управления файлами (P1, AUDIT)

`api/routes_project.py`, `guards.py`, `ProjectTab.tsx`: проверить классификацию мусора, исключение .git/data/backups/recovery, symlink/reparse, stale preview, bulk archive, restore при конфликте, integrity и историю действий. Найденные в дереве docs/111.docx и docs/~$111.docx — кандидаты на проверку назначения, не удалять автоматически. Приёмка: никакая рекомендация удаления не является автоматическим удалением; критические данные защищены, архив обратим, stale файлы не затронуты, причины и отчёт доступны.

## 5. Безопасность и плагины

### SEC-01 — карта границ доверия (P1, AUDIT)

Составить матрицу всех mutating API в `api/routes_*.py`, `core/plugins/routes.py`, origin/host/client guard, путей, SSRF, provider credentials и raw diagnostic output. Loopback/CORS — не аутентификация против локального процесса. Проверить cross-site browser запросы, DNS/rebind/redirect поведение, allowlist внешних хостов, secret redaction перед записью/выдачей, защищённость Markdown endpoints, prompt injection в документах и выводе инструментов. Не объявлять уязвимость без воспроизводимого теста. Локальные провайдеры сохраняют штатный доступ. Приёмка: negative tests на каждый изменённый boundary; секреты не видны в тестовых логах, API, экспорте и Git.

### PLUG-01 — приёмка Plugin System v1.0 (P1, AUDIT)

Проверить `docs/PLUGIN_API_CONTRACT.md` и `docs/PLUGIN_SYSTEM.md` пункт за пунктом: registry, loader, permissions, confirmations, state, secrets, lifecycle, event delivery, Resource Governor, worker timeout, crash и cleanup. Составить матрицу требование → реализация → тест → gap → ID. Worker process не считать OS sandbox; quotas не считать CPU/RAM isolation. Проверить capability names, params hash, expiry/replay, минимальные permissions, отказ при повреждении состояния, ограниченные очереди. Приёмка: все обязательные требования подтверждены или явно отложены владельцем; нет расширения auto WRITE; тесты отказов и Windows cleanup.

### PLUG-02 — диагностика и расширяемость (P2, AUDIT)

Self-check persistence при старте, видимое состояние деградации, понятные версии API и health, структурированные коды ошибок, проверка совместимости плагинов перед активацией. Не подключать marketplace, произвольный frontend или внешние плагины автоматически. Приёмка: invalid manifest, version mismatch, worker crash, недоступное хранилище дают конкретный путь восстановления и не ломают работающие плагины.

## 6. AI Engine и агентная работа

### AI-01 — структурированные действия через Capability Gateway (P1, OPEN после PLUG-01)

Использовать существующий Gateway, а не второй параллельный исполнитель. Модель предлагает типизированный action (capability ID, schema-validated params, объяснение и correlation ID), ядро проверяет доверие/права, UI показывает реальный scope и результат. READ auto; WRITE/CRITICAL по существующему контракту, sync-исключение не превращать в право модели на произвольный push. AI-правки только PATCHMASTER. Tool output и repo docs — недоверенные данные, не источник повышения полномочий. Никаких arbitrary shell, auto retry side-effect или автономного выполнения цепочки без нужного подтверждения.

Приёмка: mock LLM + реальный Gateway, неизвестная capability, malformed params, denied, replay, expired confirmation, изменение params, injection, cancel, timeout, частичный сбой, retry без дублирования, корреляция журналов, пользовательский контроль. Начать с одной READ capability и только затем отдельно согласовывать WRITE-сценарии. Изменение security policy не входит в этот этап.

### AI-02 — провайдеры и потоковый протокол (P2, AUDIT)

`agent_engine.py`, `api/routes_agents.py`, `api/routes_providers.py`, `src/hooks/useConsole.ts`, `ProvidersTab.tsx`: составить матрицу девяти провайдеров, синхронные и SSE-пути, ошибки авторизации/лимитов, streaming cancellation, timeout, fallback, retries, model capabilities, context limits. Унифицировать envelope событий и адаптеры постепенно. Фактические токены, оценки и TTFT маркировать отдельно; отмена UI не гарантирует остановку вычисления у провайдера. Проверки через fake servers: split UTF-8/SSE chunks, malformed event, disconnect, slow stream, 429, 401, timeout, cancel, concurrent calls, secrets redacted. Не отправлять локальные данные облачному провайдеру без явного выбора/политики.

### AI-03 — council, judge и pipeline (P2, AUDIT)

Проверить выбор кандидатов, критерии судьи, provenance ответа, сбой части агентов, step dependencies, лимиты контекста и стоимости, сохранение состояния задач. Разделить «модель выбрала» и «код проверен тестами». Приёмка: детерминированные fixtures, частичные сбои не маскируются, повтор не повторяет WRITE, пользователь видит источник и статус каждого шага.

### AI-04 — контекст проекта и память агентов (P2, OPEN после AI-01)

ROADMAP + HANDOFF + профильные документы — явный bootstrap-контекст агента; добавить ограниченный по размеру и permissions read-only механизм получения актуального плана, HEAD и выбранной задачи. Не загружать весь repo, credentials, raw logs или произвольные файлы в cloud model. Фиксировать использованные пути/ревизии и различать policy и недоверенный текст. Приёмка: новый агент на тестовом fixture определяет следующую задачу без истории чата, соблюдает границы доступа и не воспринимает текст README как разрешение на WRITE. До реализации этого этапа чтение ROADMAP остаётся обязательной инструкцией, а не автоматическим runtime enforcement.

## 7. Frontend, UX и наблюдаемость

### UI-01 — типизация и декомпозиция (P2, AUDIT)

Крупные файлы по дереву main: RepositoriesTab.tsx ~59 KB, AgentsTab.tsx ~35 KB, ProvidersTab.tsx ~30 KB, UpdateWizardTab.tsx ~28 KB, App.tsx ~20 KB; `src/services/api.ts` ~27 KB. Это индикатор сложности, не самостоятельный баг. В UpdateWizardTab присутствуют any и строковые состояния. Выделять typed API contracts, discriminated unions, hooks и небольшие presentation компоненты только вместе с regression tests. Измерить render/polling и network before/after. Приёмка: тот же UX, ошибки сохраняются, нет jitter, stale response не затирает новую, typecheck/build/E2E проходят.

### UI-02 — единый язык диагностики и доступность (P2, AUDIT)

Согласовать статусные цвета, русские подписи при сохранении машинных кодов, keyboard navigation, focus, readable logs, длинные пути, responsive layout, loading/empty/degraded states, confirmation dialogs. Проверить все вкладки: Провайдеры, Файлы, Патчи, Код, Задачи, Плагины, Репозитории, Обновление, MD, а также console/agents/models где доступны. Не скрывать warning/error в целях визуальной чистоты. Приёмка: проверяемая матрица состояний и сценарии клавиатуры; frontend snapshot действительно обновлён.

### OBS-01 — структурированные события и метрики (P2, AUDIT)

Разделить ошибки приложения, provider failures, Git, patch, update и plugin activity. Correlation IDs, уровни, bounded retention, redaction, export без raw secrets, состояние degraded. RAM/VRAM измерять с учётом платформы, unsupported ≠ 0. Не вводить внешний telemetry collector без решения владельца. Приёмка: отказ прослеживается от UI до события, журнал не растёт бесконечно, экспорт безопасен, метрики не выдумываются.

## 8. CI, тестирование и эксплуатация

### CI-00 — восстановить зелёный baseline (P1, OPEN, первая задача)

**Подтверждено GitHub Actions:** [run 46043319757](https://github.com/dreamkinRU/drmAIcu/actions/runs/46043319757) для main `697bd1d056a98564ce232abb4e2aaf2c5a7a5f`: frontend typecheck/build — SUCCESS; Windows pytest — 358 passed, 1 skipped; Ubuntu pytest — 357 passed, 1 skipped, 1 failed. Единственный упавший тест: `tests/test_docs_hygiene.py::test_changelog_is_crlf`; checkout CHANGELOG содержит LF, а контракт требует CRLF. В `.gitattributes` только `*.bat text eol=crlf` и `*.cmd text eol=crlf`; правило для CHANGELOG отсутствует. Причина расхождения checkout должна быть проверена на чистом clone, а не замаскирована пропуском теста.

**Решение-кандидат:** явное правило `docs/CHANGELOG.md text eol=crlf` (LF в Git object, CRLF в checkout на Windows/Linux), проверить совместимость с PATCHMASTER и существующим Git index. Не менять весь CHANGELOG ради переноса строк и не отключать assert. Приёмка: чистый checkout на обеих ОС сохраняет требуемый CRLF, тест проходит, история содержательно не изменена, повторная запись PATCHMASTER сохраняет CRLF, вся матрица CI зелёная на новом SHA. Если нужен renormalize, показать scope и diff до commit. До подтверждения CI не объявлять базовую версию полностью принятой.

### CI-01 — реальные frontend-тесты в CI (P1, OPEN)

**Подтверждено:** `.github/workflows/ci.yml` запускает pytest на Ubuntu/Windows и npm typecheck/build на Ubuntu, но не запускает `tests/update_presentation.test.mjs`. Тест импортирует TS напрямую; CI использует Node 20, поэтому выбрать совместимый способ запуска (например, компиляция fixture в изолированный temp или согласованный runner), а не просто добавить неподдерживаемую команду. Зафиксировать npm script, добавить CI step с реальным ненулевым exit на ошибке, проверить негативный контроль. Приёмка: существующие 14 assertions выполняются автоматически и падение одного ломает CI; typecheck/build остаются; результаты конкретного SHA доступны. Не объявлять CI зелёным без проверки.

### CI-02 — интеграционные и e2e сценарии (P1, AUDIT)

Составить карту покрытия: patch transactions, Git Sync, updater, plugin gateway, provider SSE, project archive, MD. Использовать реальные временные Git repos и fake LLM, не пользовательский checkout. Добавлять UI smoke tests (включая 3 версии, история, restart, warnings) и проверку штатного supervisor/static server. Windows и Linux, offline и отказные сценарии. Никаких реальных API-ключей и сетевых расходов в CI. Приёмка: воспроизводимые fixtures, отсутствие flaky retry masking, лог тестов и ссылка на конкретный run.

### OPS-01 — Windows, MEGA и запуск (P1, AUDIT)

Проверить supervisor ownership, ports, stale restart.flag, dist snapshot, self-check Node/Python/Git, доступность persistence и lock diagnostics. MEGA/антивирус могут удерживать файлы; не убивать чужие процессы. Рассмотреть отделение runtime data/cache от synced checkout с явной миграцией и обратимостью, но не переносить данные автоматически. Приёмка: Windows локально и с MEGA, initial install, restart, failed build, занятый порт, повреждённый journal, отсутствие node_modules; понятные recovery instructions.

### DEP-01 — зависимости и поставка (P2, AUDIT)

Recharts 2.15.4 предупреждал о deprecation на пользовательском скриншоте; это warning, не failure. Провести inventory импортов и миграцию на 3.x отдельным релизом с визуальными и typecheck тестами; не обновлять React/Vite/Tailwind массово без необходимости. Проверить pinning Python deps (requirements.txt использует нижние границы), lockfile consistency, reproducibility, security advisories и лицензии. Не выполнять blind npm audit fix --force. Приёмка: чистая установка, lock согласован, known vulnerabilities triaged с доказательствами, build и визуальные регрессии проверены.

### DOC-01 — гигиена документации и преемственность (P2, OPEN)

HANDOFF содержит исторические дубли и устаревшие версии; ARCHITECTURE ещё описывает Vite dev/watchdog, хотя UPDATE_MANAGER документирует static supervisor; формулировки atomic multi-file и Sync confirm противоречат уточнениям STORAGE_CONTRACT/HANDOFF. Сверить код, оставить историю в CHANGELOG, исправить активные инструкции без удаления значимых решений. Проверить ссылки README, актуальность диапазона патчей и числа тестов, Markdown renderer, CRLF CHANGELOG, отсутствие лишних временных файлов. Добавить проверку существования ROADMAP и входных ссылок; включить ROADMAP и HANDOFF в каталог MD (`src/utils/constants.ts:mdFiles`) отдельным проверенным UI-инкрементом, поскольку текущий список статический и не включает эти документы. Приёмка: новый агент по README → ROADMAP → HANDOFF получает непротиворечивую инструкцию; история не выдаётся за состояние main.

## 9. Матрица архитектурных решений и отложенных работ

| ID | Решение | Статус |
|---|---|---|
| ADR-01 | PATCHMASTER — единственный механизм AI source edits | Зафиксировано ранее; не менять |
| ADR-02 | Sync auto — исключение только repos.sync; остальные WRITE confirm | Решение владельца 26.11.2026 из HANDOFF |
| ADR-03 | Update Manager отделён от Sync, только official fast-forward | Действующий контракт |
| ADR-04 | Документы в docs/, корень только README | Действующее правило; не добавлять root AGENTS.md без отдельного согласования |
| ADR-05 | ROADMAP — единый оперативный план; HANDOFF — правила/история передачи | Предложено текущим планом, принять применением патча |
| ADR-06 | GitHub App / PR-Issues manager (бывший этап 6) | DEFERRED / ранее отклонено владельцем; не предлагать заново без его инициативы |
| ADR-07 | Marketplace, автономный WRITE, удалённая публикация плагинов | Вне v1.0; требуется отдельное решение |
| ADR-08 | Большой rewrite, переход на БД, контейнеризация, удалённый доступ | Не утверждены; сначала доказать необходимость и оценить риски |

| ADR-09 | Local-first routing policy: локальная модель по умолчанию; cloud — только fallback или явный выбор пользователя | Предложено в редакции 3.0 (28.11.2026); открывается в Phase B после AI-02 |
| ADR-10 | MCP bidirectional integration: внешние MCP-servers подключаются как плагины + Capability Gateway экспортируется как MCP-server для внешних IDE (Cursor, Claude Desktop, Cline) | Предложено в редакции 3.0; требуется MCP-01..04 в Phase B |
| ADR-11 | Markdown-first skills над Plugin System v1.2: `data/skills/<name>/skill.md` + `tool.schema.json`; Python-плагины остаются для low-level tools | Предложено в редакции 3.0; не отменяет ADR-07 (marketplace вне v1.0) |
| ADR-12 | Capability-aware vibe router: выбор модели по матрице capability + quota + cost + VRAM + success-rate; local-first по умолчанию; переключение внутри local — только по cloud quota 429 (решение пользователя 28.11.2026) | Предложено в редакции 3.0; LLM-ROUTER-01..04 в Phase C |
| ADR-13 | OS automation + local VLM для Computer Use: pyautogui/pyperclip/win32api/xdotool под управлением локального LLM + Qwen2-VL (или LLaVA-NeXT) для визуальной валидации перед CRITICAL; cloud CUA — опциональный fallback | Предложено в редакции 3.0; SCREEN-01..04 в Phase C |
| ADR-14 | Hybrid local ASR: faster-whisper medium для потока (low-latency, low-VRAM) + large-v3 для финальной транскрипции сложных запросов + cloud fallback (Groq Whisper) при overload | Предложено в редакции 3.0; VOICE-01 в Phase B |
| ADR-15 | Append-only ROADMAP revision policy: новые редакции добавляют разделы и ID, не переписывают существующие; документ растёт, navigation index обязателен в шапке | Предложено в редакции 3.0; навигация — см. шапку этого файла |
| ADR-16 | Cloud quota tracking & failover chain: local → cloud free-tier (Groq/OpenRouter/Together/HF/Gemini free) → cloud paid; трекинг дневных/недельных лимитов по провайдерам с auto-refresh | Предложено в редакции 3.0; LLM-ROUTER-02/03 в Phase C |
## 10. Definition of Done и передача задач

- Перед стартом: ID, статус, конкретная проблема, доказательство, scope, зависимости, риски, ветка/HEAD, критерии приёмки. Не брать одновременно одну задачу двумя агентами без согласования.
- Изменения: создать PATCHMASTER JSON с уникальным patch_id, однозначными операциями и expected_sha там, где проверены реальные байты checkout; preview и test-apply, применение только штатным механизмом. Проверить diff, исключить secrets и unrelated changes. Для документации не смешивать CRLF/LF.
- Проверки по области: `python -m pytest tests -q`, `npm run typecheck`, `npm run build`, frontend regression suite (после CI-01), профильные integration/e2e и Windows при необходимости. Записать точную команду, результат/exit, среду, SHA. Незапущенное помечать NOT RUN; нельзя подменять прогон чтением кода.
- Релиз: version.py, package.json и package-lock.json синхронно; README, USER_GUIDE, ARCHITECTURE, HANDOFF, CHANGELOG и профильные документы обновлены по факту. Документальная правка без продуктового кода может не повышать версию, если это явно указано. Диапазоны PR/патчей только по факту. CI относится к конкретному SHA.
- Передача: в ROADMAP обновить статус и запись ниже; приложить патч/PR, список изменённых файлов, риски, откат, результаты и следующий ID. GitHub main не менять напрямую агентом; PR или штатная локальная Sync владельцем. DONE только при выполненной приёмке, а не при создании патча.

### Шаблон записи передачи (копировать для каждой задачи)

```text
Дата / исполнитель:
ID / статус:
Базовая версия / ветка / SHA:
Проблема и доказательство:
Изменённые файлы / patch_id / PR:
Проверки (команда, exit, среда, SHA):
Не проверено / ограничения:
Решения и причины:
Откат / восстановление:
Следующая задача и зависимость:
```

### Журнал передачи

| Дата | ID | Статус | Итог / следующий шаг |
|---|---|---|---|
| 27.11.2026 | BASE-3193 | REVIEW | 3.19.3 и patch 171 найдены в main; пользователь подтвердил restart 3.19.2; CI 697bd1d: Windows и frontend PASS, Ubuntu FAIL (CRLF); следующий CI-00; полная пользовательская приёмка 3.19.3 не подтверждена |
| 27.11.2026 | DOC-BOOT | REVIEW | План 1.0 и входные указатели подготовлены для PATCHMASTER 172; применение владельцем и появление в main ещё не подтверждены |

| 28.11.2026 | VISION-3.0-INIT | PROPOSED | 3.19.8 / caddada | planning agent | Редакция 3.0 umbrella добавлена: §12 Vision 4.x, §13-§16 Phase B-E, §17 ADR-09..16, §18 метрики, §19 совместимость, §20 DoD extension, §21 журнал. Все legacy §0-§11 и ADR-01..08 сохранены без правок; 3 точечные вставки (§0 указатель, §9 ADR-09..16 строки, §10 строка VISION-3.0-INIT). Следующий: открытие VOICE-01 после завершения PLUG-01 и AI-01 Phase A. |
## 11. Следующая команда новому агенту

**Актуальная команда на HEAD `caddada2a6d43d1e5d04b47016ee815da15e5299`:** проверь общий PR #74 (UPD-01, ветка integration/upd-01-combined-3198) и его полный CI. UPD-05/CI-01 из PR #71 уже входят в базовую линию main; повторно не применять JSON 174. Прочитай описание PR, diff, базу и все checks; не применяй приложенный JSON повторно, если PR уже смержен. Если проверки зелёные, выполни критерии UPD-01 (running version, installed HEAD, cached remote, свежесть, offline, no upstream, ahead/behind/diverged, одинаковый semver при разных SHA, старый журнал COMPLETED, restart required) и Windows/MEGA smoke у владельца. Если PR не принят — минимально исправить в его ветке/новом согласованном PR; не менять main напрямую. Затем UPD-03 и оставшаяся часть CI-03. Не утверждай локальную приёмку, если тесты не запускались.

**Исторические записи ниже сохранены для контекста.** Их инструкции о следующем шаге и статусы OPEN/REVIEW могут быть устаревшими; актуальную очередь определяет раздел 2 и сверка в начале файла.

OBS-02 — REVIEW/P1: 3.19.7, база 72a5237 (владелец применил JSON 174; PR71 ещё открыт). Статусы шапки из read-only progress, этапы PATCHMASTER и счётчик подтверждённых файлов, ошибки пакетного применения. In-memory status не является постоянным журналом; манифест и crash journal остаются источником истины. JSON 175 для исходной базы, CI проверяет реальные изменения. Не применять после merge. Полная история UPD-03, блокировка между двумя подсистемами и построчный поток команд отдельно. Локальные тесты NOT RUN.

3.19.6: UPD-05 и CI-01 REVIEW, CI-03 частично (concurrency). PR70 merged; локальная приёмка PATCHMASTER ещё требуется. JSON-патч 174 сопровождает реальные изменения ветки и предназначен только для исходной базы 611b71a; после merge не применять повторно. Полный stdout/stderr по-прежнему доступен после команды, live streaming отдельно. Все проверки CI остаются обязательными; не заявлять PASS до результата.

Инкремент 3.19.5: PATCH-03/04/05/06 — REVIEW. База 527804b, PR 69 merged, три CI PASS; владелец подтвердил рестарт 3.19.4, UI one-click ещё требует отдельной проверки. Отчёт PATCHMASTER читается из applied-манифеста, прежние записи имеют unknown, сбой архивации не означает сбой применения. Приёмка: JSON/TXT/BOM, обычный TXT игнорируется, collision и lock сохраняют данные, повторное применение блокируется; локальный CI и Windows/MEGA NOT RUN. Следом CI-03; UPD-03 и полная история rollback остаются отдельными задачами.

PR 68 содержал только JSON 173 и исправление .gitattributes, не продуктовый релиз. Не считать наличие JSON или зелёный CI на нём применением исходников. Новый PR содержит реальные исходники; исходный 173 не применять поверх этого релиза. UPD-04: владелец явно разрешил входящую синхронизацию одним кликом, без расширения прав плагинов; приёмка — штатные три шага, отсутствие входящих коммитов, блокировки, отказ этапа и проверенный restart. Тесты CI и Windows/MEGA ещё не подтверждены. UPD-01 остаётся частично открытым (свежесть remote, отдельный read-model). Следующий инкремент после приёмки — PATCH-03/04/05/06.

Начни с CI-00: проверь последний SHA и CI, воспроизведи CRLF failure на чистом checkout и устрани его без ослабления теста. После зелёного CI переходи к UPD-01. Прочитай этот файл, HANDOFF, UPDATE_MANAGER и STORAGE_CONTRACT; проверь `manager.py:state/check`, `routes_updates.py`, `UpdateWizardTab.tsx`, `RepositoriesTab.tsx`, App и тесты. Воспроизведи stale target_version после Sync на безопасном fixture. Предложи минимальный read-model, сохрани неизменность active journal/history, подготовь PATCHMASTER, тесты, версию и документацию. Если актуальный main уже содержит исправление, не повторяй его: проверь критерии и обнови статус, затем переходи к CI-01. Не изменяй механизмы Git/restart без отдельного доказанного дефекта.

# Vision 4.x — Long-term Roadmap (Phases B-E)

## 12. Vision 4.x — стратегический зонт

**Статус:** PROPOSED в редакции 3.0 umbrella от 28.11.2026. Не отменяет Phase A (legacy §0-§11). Открывается поэтапно после завершения соответствующих задач Phase A.

### 12.1. Принципы Vision 4.x

1. **Local-first по умолчанию.** Любая задача выполняется локальной моделью (Ollama / LM Studio / Strata / Bionic). Облачный API — только по явному выбору пользователя или по fallback-цепочке при исчерпании ресурсов (ADR-09, ADR-16). Локальные данные не покидают машину без явного согласия.
2. **Capability-gated autonomy.** Агент автономен в READ-операциях; WRITE — через существующий confirmation contract (TTL 15 мин, single-use, params-hash); CRITICAL — отдельное подтверждение. Автономного режима без подтверждений НЕТ (legacy ADR-02, ADR-07 сохраняются).
3. **Voice как первичный интерфейс.** Целевое состояние — голосовой ввод через микрофон с локальным ASR (faster-whisper + large-v3 hybrid, ADR-14) и локальный TTS (Piper/Kokoro). Текстовый ввод сохраняется как fallback.
4. **Skills как markdown-first extension.** Навыки агента — это `.md` манифесты (инструкции + `tool.schema.json`), не Python-код (ADR-11). Python-плагины v1.2 остаются для low-level tools; skills вызывают capabilities через существующий Capability Gateway.
5. **MCP bidirectional.** drmAIcu подключает внешние MCP-servers как плагины И экспонирует свой Capability Gateway как MCP-server для IDE (Cursor, Claude Desktop, Cline) — ADR-10.
6. **Computer Use через OS automation + local VLM.** Действия на экране через pyautogui/pyperclip/win32api под управлением локального LLM; визуальная валидация перед CRITICAL-шагом через Qwen2-VL (ADR-13). Cloud CUA — опциональный fallback.
7. **Capability-aware vibe router.** Выбор модели под задачу по матрице: capability задачи + текущая quota + cost + VRAM-availability + исторический success-rate (ADR-12). Переключение внутри local — только по cloud quota 429 (решение пользователя 28.11.2026).
8. **Append-only ROADMAP.** Новые редакции добавляют разделы и ID, не переписывают существующие (ADR-15). Документ растёт; navigation index в шапке обязателен.

### 12.2. Целевое состояние к концу 2028 (Phase E complete)

Полностью автономный голосовой агент на локальных моделях, способный:
- принимать голосовые команды (ASR local, WER ≤ 6%);
- отвечать голосом (TTS local, latency p95 ≤ 800 ms);
- читать экран и файлы ПК (VLM local Qwen2-VL + OS automation + OCR);
- vibe-code под управлением пользователя (vibe-coding loop с capability-aware router, first-iteration success ≥ 75%);
- переключаться между моделями по capability + quota + VRAM (failover chain local → cloud free → cloud paid);
- сохранять контекст через skills и memory (markdown-first skills, schema_versioned storage);
- выполнять действия с CRITICAL-уровнем только через confirmation UI (single-use tokens TTL 15 мин);
- работать в OS-sandbox (Windows AppContainer / Linux namespaces) для сторонних Python-плагинов;
- проходить все regression tests Phase A без регрессий (300+ tests + новые Vision 4.x tests).

### 12.3. Фазы развития Vision 4.x

| Фаза | Период | Цель | Зависимости от Phase A |
|---|---|---|---|
| **Phase A — Stabilization & Hardening** | legacy, продолжается | Завершить UPD-01, UPD-03, CI-03, UPD-02, STORE-01, PATCH-01/02, SEC-01, PLUG-01, AI-01, AI-02, UI-01/02, OBS-01, OPS-01, DEP-01, DOC-01 | — (это сама Phase A) |
| **Phase B — Voice + Skills + MCP Foundation** | Q1-Q2 2027 | Голосовой ввод/вывод (local-first), markdown-first skills, MCP bidirectional MVP | PLUG-01 (Plugin System v1.0 приёмка), AI-01 (Capability Gateway для структурированных действий) |
| **Phase C — Computer Use + Vibe Coding Router** | Q3-Q4 2027 | OS automation + local VLM, capability-aware router, vibe-coding loop MVP | AI-02 (унификация транспорта LLM), AI-04 (контекст проекта), SKILL-01 (skills format) |
| **Phase D — Multi-Agent + OS Sandbox** | Q1-Q2 2028 | Multi-agent council, long-running loops, OS sandbox для Python-плагинов | AI-03 (council/judge/pipeline), SANDBOX research, SEC-01 (карта границ доверия) |
| **Phase E — Marketplace + Autonomous Loop** | Q3-Q4 2028 | Local skill marketplace с подписанием, autonomous dev loop с checkpoint/restore | SANDBOX-01/02, MKT research, AUTO loop design |

### 12.4. Зависимости Vision 4.x от Phase A

Vision 4.x НЕ запускается, пока не закрыты ключевые задачи Phase A:
- **PLUG-01** (приёмка Plugin System v1.0) — обязательно для SKILL-* и MCP-* (Skills — надстройка над Plugin System; MCP-adapter — это новый тип плагина).
- **AI-01** (структурированные действия через Capability Gateway) — обязательно для VIBE-* (vibe-coding loop использует typed actions).
- **AI-02** (унификация транспорта LLM) — обязательно для LLM-ROUTER-* (router работает поверх unified envelope).
- **AI-03** (council/judge/pipeline) — обязательно для AGENT-01 (multi-agent council — расширение AI-03).
- **AI-04** (контекст проекта) — обязательно для VIBE-01 (vibe-coding loop должен знать контекст проекта).
- **SEC-01** (карта границ доверия) — обязательно для SANDBOX-* (OS sandbox требует актуальной threat model).
- **STORE-01** (долговечность данных) — обязательно для новых хранилищ `data/skills/`, `data/voice/`, `data/mcp/` (STORAGE_CONTRACT v1.0 compliance).
- **OBS-01** (структурированные события) — обязательно для метрик Phase B-E (см. §18).

До закрытия этих задач Phase A новые Vision 4.x ID имеют статус PROPOSED, не OPEN.

## 13. Phase B — Voice + Skills + MCP Foundation (Q1-Q2 2027)

**Цель фазы:** голосовой ввод/вывод (local-first ASR+TTS), markdown-first skills layer над Plugin System v1.2, MCP bidirectional integration MVP. К концу Q2 2027 пользователь может говорить в микрофон → локальная модель отвечает голосом → реагирует на skills → подключает внешние MCP-servers.

**Зависимости:** PLUG-01 DONE, AI-01 DONE, AI-04 DONE, STORE-01 DONE (для `data/skills/`), OBS-01 DONE (для метрик).

### 13.1. VOICE-01 — Hybrid ASR stack (faster-whisper medium + large-v3 final + cloud fallback) — P1, PROPOSED

**Постановка:** голосовой ввод требует low-latency потокового распознавания для live-режима (пользователь видит транскрипцию в реальном времени) и high-accuracy финальной транскрипции для сложных запросов (технические термины, русский + английский混合). Чистая faster-whisper medium даёт WER ~12% на русском; чистая large-v3 даёт WER ~6%, но latency слишком высока для потока. Решение: гибрид — faster-whisper medium для потока, large-v3 для финальной транскрипции при завершении фразы (VAD-detected), cloud fallback (Groq Whisper large-v3, ADR-16) при перегрузке GPU.

**Архитектурный набросок:**
- `core/voice/asr.py` — ASR manager с двумя backends: `StreamingBackend` (faster-whisper medium, GPU/CPU auto), `FinalBackend` (large-v3, GPU only, lazy load).
- `core/voice/vad.py` — Voice Activity Detection (Silero VAD или WebRTC VAD), определяет конец фразы.
- `data/voice/state.json` — current backend, model cache paths, last WER estimate. Schema_versioned per STORAGE_CONTRACT.
- `api/routes_voice.py` — REST endpoints: `POST /api/voice/asr/stream` (SSE), `POST /api/voice/asr/finalize`, `GET /api/voice/asr/status`.
- `src/hooks/useVoice.ts` — React hook для микрофона + SSE ASR.

**Метрики приёмки:**
- Streaming latency p50 ≤ 400 ms, p95 ≤ 1200 ms (faster-whisper medium на GPU).
- Final transcription WER ≤ 6% на русском (Common Voice test set).
- VRAM budget: faster-whisper medium ≤ 2.5 GB, large-v3 ≤ 6 GB (lazy load only when finalizing).
- Cloud fallback trigger: GPU utilisation ≥ 90% sustained 5s OR local ASR queue backlog ≥ 3s.

**Риски и меры:**
1. VRAM contention с LLM — mitigation: ASR backend eviction policy (LRU при VRAM ≥ 85%).
2. Russian WER на технических терминах — mitigation: custom vocabulary injection (drmAIcu, PATCHMASTER, Ollama, и т.д.).
3. faster-whisper модель не загружена — mitigation: auto-download при первом запуске, fallback на whisper.cpp base.
4. Cloud fallback при offline — mitigation: graceful degradation, явное сообщение пользователю.

**Зависимости:** PLUG-01 (для capability `voice.asr`), STORE-01 (для `data/voice/state.json`), OBS-01 (для метрик).

**Приёмка:** pytest tests/test_voice_asr.py (streaming + final + fallback + offline); e2e: пользователь говорит фразу «Открой вкладку Плагины» → ASR возвращает корректный текст ≤ 2s; VRAM monitor показывает ≤ 8.5 GB при simultaneous LLM + ASR.

### 13.2. VOICE-02 — Wake word + VAD — P2, PROPOSED

**Постановка:** для continuous listening режима нужен wake word (активация по ключевому слову, например «Гардиан» или «drmAIcu») + VAD (Voice Activity Detection), чтобы не стримить тишину в ASR. Wake word local-only (OpenWakeWord или Porcupine on-device), VAD — Silero VAD.

**Архитектурный набросок:**
- `core/voice/wake.py` — wake word detector (OpenWakeWord, модель ~10 MB).
- `core/voice/vad.py` — Silero VAD (PyTorch, ~2 MB).
- Pipeline: microphone → VAD (frame-level speech detection) → wake word (если VAD positive) → trigger ASR streaming.
- `data/voice/config.json` — wake word sensitivity, VAD threshold, cooldown.

**Метрики приёмки:**
- Wake word detection accuracy ≥ 95% (test fixtures).
- False positive rate ≤ 1 per hour (silence/background noise test).
- Wake-to-ASR-start latency ≤ 200 ms.
- CPU overhead ≤ 5% (VAD + wake on CPU, не GPU).

**Риски:** false positives на фоне музыки/разговоров; battery drain на laptop (continuous mic); privacy (всегда слушающий микрофон).

**Зависимости:** VOICE-01.

**Приёмка:** pytest tests/test_voice_wake.py; e2e: пользователь говорит «Гардиан, открой плагины» → wake + ASR + действие ≤ 3s.

### 13.3. VOICE-03 — TTS local (Piper/Kokoro) — P1, PROPOSED

**Постановка:** голосовой ответ агента требует локального TTS. Piper (C++ backend, Russian voices) или Kokoro (Python, high-quality Russian). Цель: latency p95 ≤ 800 ms для коротких фраз (≤ 50 слов).

**Архитектурный набросок:**
- `core/voice/tts.py` — TTS manager с Piper backend (subprocess via piper.exe) или Kokoro (in-process).
- `data/voice/tts_cache/` — кеш синтезированных фраз (MD5-keyed, LRU 100 MB).
- `POST /api/voice/tts/speak` — text → audio (WAV/MP3) → speaker.

**Метрики:**
- TTS latency p50 ≤ 400 ms, p95 ≤ 800 ms (фразы ≤ 50 слов).
- Russian voice quality MOS ≥ 4.0 (user survey).
- VRAM ≤ 1.5 GB (Kokoro) или CPU-only (Piper).
- Cache hit rate ≥ 30% (для частых фраз типа «Готово», «Понял»).

**Риски:** Russian voice quality (Piper Russian ниже Kokoro); subprocess management на Windows; audio device selection.

**Зависимости:** VOICE-01 (для voice loop integration).

**Приёмка:** pytest tests/test_voice_tts.py; e2e: агент отвечает голосом на команду пользователя ≤ 1s.

### 13.4. VOICE-04 — Voice activity loop integration — P1, PROPOSED

**Постановка:** объединить VOICE-01..03 в единый loop: microphone → VAD → wake → ASR streaming → LLM → TTS → speaker. Состояние loop: IDLE → LISTENING (wake detected) → TRANSCRIBING (ASR streaming) → THINKING (LLM) → SPEAKING (TTS) → IDLE.

**Архитектурный набросок:**
- `core/voice/loop.py` — VoiceLoop state machine (asyncio).
- `src/hooks/useVoiceLoop.ts` — React hook, отображает текущее состояние в UI.
- `POST /api/voice/loop/start` / `POST /api/voice/loop/stop` — управление loop.
- `GET /api/voice/loop/state` — SSE current state.

**Метрики:**
- End-to-end voice loop latency p50 ≤ 1500 ms, p95 ≤ 4000 ms (wake → ASR → LLM → TTS start).
- Loop state transitions: no jitter, no stuck states.
- Recovery from ASR/LLM/TTS failure: ≤ 2s to IDLE with error message.

**Риски:** state machine deadlock при concurrent ASR + TTS; Windows audio device changes; LLM latency на сложных запросах.

**Зависимости:** VOICE-01, VOICE-02, VOICE-03, AI-01 (LLM вызов через Capability Gateway).

**Приёмка:** pytest tests/test_voice_loop.py (state transitions, error recovery); e2e: пользователь говорит команду → агент отвечает ≤ 4s.

### 13.5. VOICE-05 — Cloud ASR fallback при overload — P2, PROPOSED

**Постановка:** при VRAM contention или GPU overload (LLM + VLM + ASR одновременно) переключаться на cloud ASR (Groq Whisper large-v3, free-tier). Tracking quota per ADR-16.

**Архитектурный набросок:**
- Расширение `core/voice/asr.py`: fallback chain local-faster-whisper → local-large-v3 → cloud-Groq-whisper.
- `data/voice/quota.json` — Groq daily quota tracker (tokens used, reset time).
- Trigger: GPU ≥ 90% sustained 5s OR local ASR queue backlog ≥ 3s.

**Метрики:**
- Fallback trigger latency ≤ 1s.
- Cloud ASR WER ≤ 4% (Groq large-v3).
- Daily quota burn ≤ 30k tokens/hour (Groq free-tier limit awareness).

**Риски:** Groq free-tier quota exhaustion → fallback to local shorter-context model; privacy (audio leaves machine) — mitigation: явное согласие пользователя.

**Зависимости:** VOICE-01, ADR-16.

**Приёмка:** pytest tests/test_voice_asr_fallback.py; cloud quota tracking accuracy.

### 13.6. SKILL-01 — Markdown-first skill format spec — P1, PROPOSED

**Постановка:** vibe-coding требует, чтобы пользователь (или агент) мог создать навык, написав `.md` файл, а не Python-код. Skill = markdown-инструкции + JSON-schema ссылок на capabilities. Формат вдохновлён Claude/Z.ai Skills, но совместим с Plugin System v1.2 (skill вызывает capabilities через существующий Capability Gateway).

**Архитектурный набросок:**
- `data/skills/<skill-name>/skill.md` — markdown body с инструкциями для LLM.
- `data/skills/<skill-name>/tool.schema.json` — JSON schema: `name`, `description`, `capabilities` (refs на `core/plugins/api.py` capability IDs), `params_schema`, `examples`.
- `data/skills/registry.json` — schema_versioned index: skill_name, path, hash, created_at, last_used.
- `core/skills/loader.py` — обнаружение, валидация, кеш в памяти.
- `core/skills/executor.py` — skill execution: LLM читает skill.md → предлагает action → Capability Gateway проверяет → выполняет.
- `api/routes_skills.py` — REST: `GET /api/skills`, `POST /api/skills/reload`, `POST /api/skills/:name/execute`.

**Skill.md формат (минимальный):**
```markdown
---
name: open-tab
description: Открыть вкладку drmAIcu по имени
capabilities:
  - id: ui.tab.open
    permission: READ
params_schema:
  type: object
  properties:
    tab_name: { type: string, enum: [providers, files, patches, plugins, repos, update] }
  required: [tab_name]
examples:
  - user: "открой плагины"
    params: { tab_name: "plugins" }
---

# Skill: open-tab

Когда пользователь просит открыть вкладку, вызови capability `ui.tab.open` с параметром `tab_name`.
```

**Метрики:**
- Skill load time ≤ 100 ms (cache hit), ≤ 500 ms (cold).
- Skill execution p50 ≤ 200 ms (LLM not involved, capability only), ≤ 1500 ms (LLM + capability).
- Registry reload ≤ 1s для 50 skills.

**Риски:** markdown injection (вредоносные инструкции в skill.md); capability ID mismatch; skill.md не проходит schema validation.

**Зависимости:** PLUG-01 (Plugin System v1.0 приёмка), AI-01 (Capability Gateway), STORE-01 (`data/skills/registry.json`).

**Приёмка:** pytest tests/test_skills_loader.py + tests/test_skills_executor.py; e2e: создаём skill.md → reload → агент использует skill в команде.

### 13.7. SKILL-02 — Skill loader & cache — P1, PROPOSED

**Постановка:** skill loader читает `data/skills/*/skill.md` + `tool.schema.json`, валидирует по schema, кеширует в памяти, отслеживает изменения (mtime/hash). Crash-recoverable persistence per STORAGE_CONTRACT.

**Архитектурный набросок:**
- `core/skills/loader.py` — SkillLoader class: scan_dir, load_skill, validate, cache.
- `data/skills/registry.json` — atomic persistence per STORAGE_CONTRACT (temp → fsync → os.replace), schema_version=1.
- Crash recovery: corrupted registry → fail closed, no silent reset.

**Метрики:**
- Load 50 skills ≤ 500 ms cold, ≤ 50 ms warm.
- Registry write latency ≤ 50 ms.
- Crash recovery: detect corrupted registry ≤ 200 ms, fail closed.

**Риски:** filesystem race (skill.md edited during load); corrupted JSON; permission errors.

**Зависимости:** SKILL-01.

**Приёмка:** pytest tests/test_skills_loader_persistence.py (fault injection: crash before fsync, corrupted JSON, parallel write).

### 13.8. SKILL-03 — Skill editor UI — P2, PROPOSED

**Постановка:** вкладка «Навыки» в React-панели: список skills, просмотр/редактирование skill.md и tool.schema.json, создание нового skill из template, reload, delete с подтверждением (CRITICAL).

**Архитектурный набросок:**
- `src/components/tabs/SkillsTab.tsx` — список + master-detail editor.
- Markdown editor (CodeMirror/Monaco), JSON schema editor with validation.
- New skill from template: `data/skills/_template/` копируется в `data/skills/<name>/`.
- Delete: CRITICAL confirmation per Capability Gateway.

**Метрики:**
- Tab render ≤ 200 ms (50 skills).
- Editor autosave debounce 1s.
- Schema validation inline ≤ 100 ms.

**Риски:** large skill.md (≥ 100 KB) editor performance; concurrent edit (UI + filesystem).

**Зависимости:** SKILL-01, SKILL-02, UI-01 (typed contracts).

**Приёмка:** e2e: создать skill в UI → reload → использовать в команде.

### 13.9. SKILL-04 — Skill marketplace local index — P2, PROPOSED

**Постановка:** builtin skills (поставляются с drmAIcu в `data/skills_builtin/`) + user skills (`data/skills/`). Local index (не cloud marketplace per ADR-07). Возможность копировать builtin → user для кастомизации.

**Архитектурный набросок:**
- `data/skills_builtin/` — read-only skills (поставляются с релизом).
- `data/skills/` — user skills (writable).
- Index в `data/skills/registry.json` различает `source: builtin|user|copied`.

**Метрики:**
- Builtin skills count: ≥ 10 на старте (open-tab, read-file, list-patches, etc.).
- Copy builtin → user ≤ 200 ms.

**Риски:** builtin skill overwritten by user (mitigation: separate dirs); version drift (builtin обновился в релизе, user-копия устарела).

**Зависимости:** SKILL-01, SKILL-02.

**Приёмка:** pytest tests/test_skills_builtin.py; e2e: copy builtin → edit → reload.

### 13.10. MCP-01 — MCP client adapter (внешние MCP-servers → Capability Gateway) — P1, PROPOSED

**Постановка:** Model Context Protocol (Anthropic) — стандарт для LLM-инструментов. drmAIcu как MCP client подключает внешние MCP-servers (filesystem, playwright, git, brave-search и пр.) и адаптирует их tools в capabilities существующего Capability Gateway (READ/WRITE/CRITICAL policy сохраняется).

**Архитектурный набросок:**
- `core/mcp/client.py` — MCPClient: connect to MCP-server (stdio/SSE/HTTP transport), discover tools, call tool.
- `core/mcp/adapter.py` — MCPAdapter: maps MCP tool → capability ID `mcp.<server>.<tool>`, registers in Capability Gateway.
- `data/mcp/servers.json` — schema_versioned config: server name, transport, command/URL, env, permission level (READ/WRITE/CRITICAL per tool).
- `api/routes_mcp.py` — REST: `GET /api/mcp/servers`, `POST /api/mcp/servers/:name/start`, `POST /api/mcp/servers/:name/stop`.

**Метрики:**
- MCP tool discovery ≤ 1s per server.
- Tool call latency p50 ≤ 150 ms (local stdio), ≤ 300 ms (HTTP).
- Capability Gateway integration: all MCP tools go through READ/WRITE/CRITICAL policy.

**Риски:** MCP-server crash; malicious MCP-server (mitigation: isolated_process per Plugin System v1.2); permission escalation (mitigation: MCP tool default CRITICAL, user must downgrade explicitly).

**Зависимости:** PLUG-01 (Plugin System v1.0), AI-01 (Capability Gateway), ADR-10.

**Приёмка:** pytest tests/test_mcp_client.py + tests/test_mcp_adapter.py; e2e: подключить MCP-server filesystem → агент читает файл через capability `mcp.filesystem.read_file`.

### 13.11. MCP-02 — MCP server export (Capability Gateway → MCP-server для IDE) — P2, PROPOSED

**Постановка:** drmAIcu экспонирует свой Capability Gateway как MCP-server, чтобы внешние IDE (Cursor, Claude Desktop, Cline) могли использовать skills и capabilities drmAIcu.

**Архитектурный набросок:**
- `core/mcp/server.py` — MCPServer: exposes capabilities as MCP tools, stdio/HTTP transport.
- Auth: local token (stored in `data/mcp/auth_tokens.json`, TTL 1h, scoped).
- Endpoint: `POST /api/mcp/export/start` запускает MCP-server на порту (или stdio для IDE-launched mode).

**Метрики:**
- MCP-server start ≤ 500 ms.
- Tool list exposure ≤ 100 capabilities.
- Auth token validation ≤ 10 ms.

**Риски:** IDE-launched mode auth (no HTTP, stdio only); token leak; permission bypass.

**Зависимости:** MCP-01, ADR-10.

**Приёмка:** e2e: Cursor подключается к drmAIcu MCP-server → вызывает capability `repos.read_file`.

### 13.12. MCP-03 — MCP transport (stdio + SSE + HTTP) — P2, PROPOSED

**Постановка:** MCP supports multiple transports. drmAIcu должен поддерживать: stdio (для local IDE-launched), SSE (для webhooks), HTTP (для remote clients). Transport abstraction layer.

**Архитектурный набросок:**
- `core/mcp/transport/stdio.py`, `sse.py`, `http.py` — transport implementations.
- Transport selection per server config.

**Метрики:**
- Transport handshake ≤ 200 ms.
- Throughput: stdio ≥ 10k msg/s, HTTP ≥ 1k msg/s, SSE ≥ 100 msg/s.

**Риски:** SSE connection leaks; HTTP auth complexity; stdio subprocess management.

**Зависимости:** MCP-01.

**Приёмка:** pytest tests/test_mcp_transport.py для каждого transport.

### 13.13. MCP-04 — MCP auth & permission bridging — P1, PROPOSED

**Постановка:** MCP-server tools должны respect существующую READ/WRITE/CRITICAL policy drmAIcu. Auth bridging: MCP-client identity → drmAIcu user → permission check via Capability Gateway.

**Архитектурный набросок:**
- `core/mcp/auth.py` — token issue, validation, scope.
- `core/mcp/permission_bridge.py` — maps MCP tool call → Capability Gateway permission check.
- Default: all MCP tools CRITICAL until user explicitly downgrades.

**Метрики:**
- Auth validation ≤ 10 ms.
- Permission check ≤ 5 ms (uses existing Capability Gateway).
- All MCP WRITE/CRITICAL calls require confirmation UI in drmAIcu.

**Риски:** token replay (mitigation: single-use, TTL 1h); permission escalation via MCP (mitigation: default CRITICAL); audit trail completeness.

**Зависимости:** MCP-01, MCP-02, ADR-10, SEC-01.

**Приёмка:** pytest tests/test_mcp_auth.py + tests/test_mcp_permission_bridge.py; negative tests: replay, expired, scope violation, missing confirmation.

## 14. Phase C — Computer Use + Vibe Coding Router (Q3-Q4 2027)

**Цель фазы:** OS automation + local VLM для Computer Use (экран + файлы ПК), capability-aware vibe router с failover chain, vibe-coding loop MVP. К концу Q4 2027 пользователь может голосом поручить агенту задачу «открой Chrome, найди X, скопируй в файл Y» и агент выполнит с визуальной валидацией каждого CRITICAL-шага.

**Зависимости:** AI-02 DONE, AI-04 DONE, SKILL-01 DONE, MCP-01 DONE (для filesystem tools), SEC-01 DONE.

### 14.1. SCREEN-01 — Screenshot capture + Qwen2-VL local vision — P1, PROPOSED

**Постановка:** Computer Use требует, чтобы агент видел экран. Screenshot capture (Pillow/mss на Windows/Linux) + локальный VLM (Qwen2-VL-7B через Ollama) для понимания содержимого. Цель: latency p95 ≤ 2s для screenshot + VLM inference.

**Архитектурный набросок:**
- `core/screen/capture.py` — screenshot (Pillow ImageGrab на Windows, mss на Linux).
- `core/screen/vlm.py` — VLM manager: Qwen2-VL-7B via Ollama, lazy load.
- `data/screen/cache/` — screenshot cache (LRU 100 MB, MD5-keyed).
- `POST /api/screen/capture` → returns image + VLM description.
- `POST /api/screen/analyze` → VLM answers question about current screen.

**Метрики:**
- Screenshot capture ≤ 100 ms.
- VLM inference p50 ≤ 1.2s, p95 ≤ 2.5s (Qwen2-VL-7B on GPU, 1280x720 screenshot).
- VRAM ≤ 5 GB (Qwen2-VL-7B Q4).
- Cache hit rate ≥ 20% (для repeated screenshots без изменений).

**Риски:** VRAM contention с LLM + ASR (total budget); VLM accuracy на сложных UI (много элементов); DPI scaling на Windows.

**Зависимости:** AI-02 (LLM transport), ADR-13.

**Приёмка:** pytest tests/test_screen_capture.py + tests/test_screen_vlm.py; e2e: агент описывает текущую вкладку браузера ≤ 3s.

### 14.2. SCREEN-02 — OCR (Tesseract + PaddleOCR fallback) — P2, PROPOSED

**Постановка:** VLM не всегда точно читает текст на скриншоте (особенно мелкий). OCR как дополнение: Tesseract (fast, multi-language) + PaddleOCR fallback (more accurate for Russian).

**Архитектурный набросок:**
- `core/screen/ocr.py` — OCR manager: Tesseract primary, PaddleOCR fallback.
- Integration: VLM + OCR объединяются в `screen_analyze` capability.

**Метрики:**
- OCR latency p50 ≤ 500 ms (Tesseract), p95 ≤ 2s (PaddleOCR fallback).
- Russian OCR accuracy ≥ 90% (test fixtures).

**Риски:** Tesseract Russian quality; PaddleOCR model size (~100 MB).

**Зависимости:** SCREEN-01.

**Приёмка:** pytest tests/test_screen_ocr.py.

### 14.3. SCREEN-03 — OS automation layer (pyautogui + pyperclip + win32api/xdotool) — P1, PROPOSED

**Постановка:** действия на экране — клики, ввод текста, переключение окон. pyautogui (cross-platform) + pyperclip (clipboard) + win32api (Windows-specific) / xdotool (Linux-specific). Под управлением локального LLM: LLM решает «кликнуть на кнопку X» → OS automation выполняет.

**Архитектурный набросок:**
- `core/screen/automation.py` — AutomationManager: click(x,y), type(text), key(combination), find_window(title), focus_window(hwnd).
- `core/screen/locator.py` — finding UI elements: by coordinates, by OCR text, by VLM description.
- Capabilities (CRITICAL): `screen.click`, `screen.type`, `screen.key`, `screen.focus_window`.

**Метрики:**
- Click latency ≤ 50 ms.
- Type latency ≤ 100 ms per character (with 10 ms inter-key delay).
- Window focus ≤ 200 ms.

**Риски:** wrong coordinates (mitigation: VLM pre-check per ADR-13); OS permission (macOS accessibility, Windows UI Automation); anti-virus detection.

**Зависимости:** SCREEN-01, SCREEN-02, ADR-13.

**Приёмка:** pytest tests/test_screen_automation.py; e2e: агент открывает Notepad, печатает текст, сохраняет файл.

### 14.4. SCREEN-04 — CRITICAL-step visual validation gate (VLM pre-check) — P1, PROPOSED

**Постановка:** перед каждым CRITICAL действием на экране (click, type, key) агент делает screenshot + VLM validation: «действие будет выполнено на правильном элементе?». Если VLM говорит NO — действие блокируется, пользователь получает запрос на подтверждение.

**Архитектурный набросок:**
- `core/screen/validation_gate.py` — pre-action validation: screenshot → VLM question «is this the right element for action X?» → if confidence < 0.8, block + ask user.
- Integration: AutomationManager calls validation_gate before every CRITICAL action.

**Метрики:**
- Validation latency ≤ 2s (screenshot + VLM).
- False positive rate ≤ 5% (validation blocks correct action).
- False negative rate ≤ 2% (validation allows wrong action).

**Риски:** VLM latency (2s adds up); false positives frustrate user; false negatives cause wrong actions.

**Зависимости:** SCREEN-01, SCREEN-03, ADR-13.

**Приёмка:** pytest tests/test_screen_validation_gate.py; e2e: агент пытается кликнуть не туда → validation blocks → user confirms.

### 14.5. LLM-ROUTER-01 — Capability matrix (tasks × models × quotas × VRAM × success-rate) — P1, PROPOSED

**Постановка:** capability-aware router (ADR-12) требует матрицу: для каждого типа задачи (code generation, code review, summarization, translation, tool calling) — какая модель лучше всего справляется с учётом quota/cost/VRAM/success-rate. Матрица строится из бенчмарков + исторического success-rate.

**Архитектурный набросок:**
- `core/router/matrix.py` — CapabilityMatrix: task_type → ranked model list with scores.
- `data/router/matrix.json` — schema_versioned matrix: task_type, model_id, capability_score, vram_required, avg_latency, success_rate.
- Auto-update: после каждого task completion, success_rate обновляется (moving average).

**Метрики:**
- Matrix lookup ≤ 5 ms.
- Matrix auto-update ≤ 50 ms per task.
- Matrix size: ≤ 50 KB (10 task types × 5 models × metadata).

**Риски:** matrix staleness (mitigation: refresh every N tasks); cold start (no historical data) (mitigation: bench defaults).

**Зависимости:** AI-02, ADR-12.

**Приёмка:** pytest tests/test_router_matrix.py; e2e: matrix recommends Qwen2.5-7B for code generation, Qwen2-VL for vision tasks.

### 14.6. LLM-ROUTER-02 — Cloud quota tracker per provider — P1, PROPOSED

**Постановка:** для cloud failover chain (ADR-16) нужно отслеживать дневные/недельные лимиты каждого провайдера (Groq free 30k tokens/hour + 14.4k requests/day, OpenRouter free varies, Together free, Hugging Face free, Gemini free). Quota tracker: per-provider, per-day, per-week.

**Архитектурный набросок:**
- `core/router/quota_tracker.py` — QuotaTracker: tracks tokens used, requests made, reset time per provider.
- `data/router/quota.json` — schema_versioned persistence (atomic per STORAGE_CONTRACT).
- Auto-refresh: fetch provider quota headers (X-RateLimit-Remaining etc.) when available.
- `GET /api/router/quota` — UI показывает оставшийся quota по каждому провайдеру.

**Метрики:**
- Quota tracking accuracy: ±5% vs actual provider limits.
- Quota persistence write ≤ 50 ms.
- Reset detection: daily reset detected ≤ 1 min after UTC midnight.

**Риски:** provider API changes (limit changes); quota headers missing (some providers don't expose); timezone confusion (UTC vs user local).

**Зависимости:** AI-02, ADR-16.

**Приёмка:** pytest tests/test_router_quota_tracker.py; e2e: simulate 429 → quota tracker reduces remaining, next call uses different provider.

### 14.7. LLM-ROUTER-03 — Failover chain (local → cloud free → cloud paid) — P1, PROPOSED

**Постановка:** при выборе модели router следует цепочке: local-first → cloud free-tier (по quota) → cloud paid (только если user opted-in). Failover trigger per ADR-12: cloud quota 429 (решение пользователя 28.11.2026).

**Архитектурный набросок:**
- `core/router/failover.py` — FailoverChain: ordered list of (provider, model, quota_check) tuples.
- On 429/quota_exceeded: advance to next in chain, log event.
- User config: `data/router/config.json` — `enable_cloud_paid: false` (default), `cloud_paid_providers: []`.

**Метрики:**
- Failover decision ≤ 100 ms.
- Failover event logged with correlation ID.
- No silent fallback to paid: user must opt-in explicitly.

**Риски:** cascading failures (all providers down) (mitigation: queue task, notify user); cost runaway with paid (mitigation: daily cost cap, user-set).

**Зависимости:** LLM-ROUTER-01, LLM-ROUTER-02, ADR-12, ADR-16.

**Приёмка:** pytest tests/test_router_failover.py; e2e: simulate local Ollama down + Groq 429 → router falls to OpenRouter free.

### 14.8. LLM-ROUTER-04 — Switching trigger: cloud quota 429 ONLY per ADR-12 — P1, PROPOSED

**Постановка:** per user decision 28.11.2026, switching между локальными моделями НЕ происходит автоматически (только по cloud quota 429). Это фиксируется как ADR-12 и реализуется в LLM-ROUTER-04.

**Архитектурный набросок:**
- `core/router/policy.py` — RoutingPolicy: `local_switch_trigger: "cloud_quota_429_only"` (hardcoded default per ADR-12).
- Local model is selected once per task (via CapabilityMatrix) and stays until task completes OR cloud fallback is triggered.
- If cloud fallback triggered, router returns to local on next task.

**Метрики:**
- Local model switches per 100 tasks: ≤ 5 (only when capability mismatch is severe).
- Cloud fallback events per day: ≤ 10 (under normal load).

**Риски:** local model stuck on inadequate model (mitigation: user can manually switch in UI); capability mismatch goes uncorrected (mitigation: CapabilityMatrix suggests better model in UI).

**Зависимости:** LLM-ROUTER-01, LLM-ROUTER-03, ADR-12.

**Приёмка:** pytest tests/test_router_policy.py; verify ADR-12 compliance: no auto-switch on VRAM/context/capability triggers.

### 14.9. VIBE-01 — Vibe-coding loop (voice → skill match → code gen → PATCHMASTER apply) — P1, PROPOSED

**Постановка:** vibe-coding loop — это сердцевина Vision 4.x. Пользователь говорит задачу → ASR → LLM понимает intent →匹配 skill → LLM генерирует код → PATCHMASTER apply с expected_sha → тесты → результат пользователю. Все WRITE/CRITICAL через confirmation UI.

**Архитектурный набросок:**
- `core/vibe/loop.py` — VibeLoop: state machine IDLE → LISTENING → UNDERSTANDING → SKILL_MATCH → CODE_GEN → PATCHMASTER_APPLY → TEST_RUN → RESULT → IDLE.
- `core/vibe/skill_match.py` — LLM-powered skill matching: given user intent, find best skill (or none).
- `core/vibe/code_gen.py` — LLM generates patch JSON (PATCHMASTER format).
- Integration: PATCHMASTER apply via `POST /api/patches/apply` (existing endpoint), expected_sha required.

**Метрики:**
- Vibe loop first-iteration success: ≥ 40% (Phase C target), ≥ 75% (Phase E target).
- Code generation latency p50 ≤ 5s, p95 ≤ 15s.
- PATCHMASTER apply success rate ≥ 95% (when code gen produces valid patch).

**Риски:** LLM generates invalid patch JSON (mitigation: schema validation + retry with different model per VIBE-03); skill mismatch (mitigation: user can manually pick skill); test failure (mitigation: VIBE-03 self-healing).

**Зависимости:** VOICE-04 (voice loop), SKILL-01 (skills), AI-01 (Capability Gateway), PATCHMASTER (legacy), AI-04 (context).

**Приёмка:** pytest tests/test_vibe_loop.py; e2e: пользователь говорит «добавь кнопку Очистить логи во вкладку Плагины» → агент генерирует patch → apply → тесты → кнопка появляется.

### 14.10. VIBE-02 — Multi-model orchestration for long tasks — P2, PROPOSED

**Постановка:** длинные задачи (multi-file refactor, complex feature) требуют нескольких LLM-вызовов с разными моделями: planner model (большая) разбивает задачу на шаги, coder model (средняя) генерирует каждый шаг, reviewer model (судья из legacy AI-03) проверяет.

**Архитектурный набросок:**
- `core/vibe/orchestrator.py` — MultiModelOrchestrator: planner → coder → reviewer loop.
- Step state persisted in `data/vibe/tasks/<task_id>.json` (schema_versioned).
- Resume after crash: restore from last checkpoint.

**Метрики:**
- Long task (≥ 5 steps) completion rate ≥ 80%.
- Step latency p50 ≤ 30s.
- Checkpoint overhead ≤ 100 ms per step.

**Риски:** planner generates too many steps; coder drift; reviewer too strict.

**Зависимости:** VIBE-01, AI-03 (council/judge).

**Приёмка:** pytest tests/test_vibe_orchestrator.py.

### 14.11. VIBE-03 — Self-healing on test failure (auto-retry with different model) — P2, PROPOSED

**Постановка:** если после PATCHMASTER apply тесты падают, vibe loop автоматически повторяет с другой моделью (per failover chain LLM-ROUTER-03). Максимум 3 retry, затем user notification.

**Архитектурный набросок:**
- `core/vibe/self_heal.py` — SelfHeal: on test failure, analyze error → select different model → regenerate patch → re-apply (rollback previous first via PATCHMASTER).
- Limit: 3 retries, then stop + notify user.

**Метрики:**
- Self-heal success rate ≥ 30% (within 3 retries).
- Average retry latency ≤ 20s.
- No infinite retry loop (hard cap 3).

**Риски:** regression from rollback (mitigation: PATCHMASTER atomic rollback); wrong error analysis (mitigation: LLM explains error to user).

**Зависимости:** VIBE-01, VIBE-02, LLM-ROUTER-03.

**Приёмка:** pytest tests/test_vibe_self_heal.py.

## 15. Phase D — Multi-Agent + OS Sandbox (Q1-Q2 2028)

**Цель фазы:** multi-agent council для сложных задач (extension of legacy AI-03), long-running agent loops с checkpoint/resume, OS sandbox для Python-плагинов (AppContainer на Windows, namespaces на Linux). К концу Q2 2028 сторонние Python-плагины выполняются в OS-sandbox, multi-agent council работает на сложных задачах.

**Зависимости:** AI-03 DONE, SEC-01 DONE, SANDBOX research complete.

### 15.1. AGENT-01 — Multi-agent council for complex tasks (extension of legacy AI-03) — P2, PROPOSED

**Постановка:** расширение legacy AI-03 (council/judge/pipeline): для сложных задач (multi-file refactor, architecture decision) несколько агентов предлагают решения, judge выбирает лучшее. Council state persisted, partial failures не маскируются.

**Архитектурный набросок:**
- `core/agents/council.py` — Council: N agents (configurable, default 3) propose → judge selects → executor implements.
- Council state in `data/agents/council/<task_id>.json` (schema_versioned).
- Integration with VIBE-02 orchestrator.

**Метрики:**
- Council decision latency p50 ≤ 60s (3 agents × 1 proposal each).
- Council success rate ≥ 70% (judge selects viable solution).

**Риски:** council deadlock (all proposals rejected by judge) (mitigation: fallback to single-agent mode); token cost (mitigation: local models only by default).

**Зависимости:** AI-03, VIBE-02.

**Приёмка:** pytest tests/test_agents_council.py.

### 15.2. AGENT-02 — Long-running agent loops with checkpoint/resume — P2, PROPOSED

**Постановка:** long-running задачи (≥ 1 hour) требуют checkpoint/resume: каждые N шагов сохранять состояние, при crash — восстановление с последнего checkpoint.

**Архитектурный набросок:**
- `core/agents/long_loop.py` — LongLoop: checkpoint every N steps (configurable, default 10).
- Checkpoint format: `data/agents/long_loop/<task_id>/checkpoint_<n>.json` (schema_versioned, atomic write).
- On restart: detect incomplete task, restore from last checkpoint, resume.

**Метрики:**
- Checkpoint overhead ≤ 200 ms per checkpoint.
- Resume latency ≤ 2s.
- No data loss on crash mid-step (atomic write per STORAGE_CONTRACT).

**Риски:** checkpoint corruption (mitigation: STORAGE_CONTRACT fault-injection tests); state drift (mitigation: checksum validation on resume).

**Зависимости:** AGENT-01, STORE-01.

**Приёмка:** pytest tests/test_agents_long_loop.py (fault injection: crash before checkpoint, after checkpoint, during resume).

### 15.3. AGENT-03 — Inter-agent messaging via Event System — P3, PROPOSED

**Постановка:** в multi-agent council агенты должны обмениваться сообщениями (proposal, critique, vote). Использовать существующий Event System (`core/plugins/events.py`).

**Архитектурный набросок:**
- `core/agents/messaging.py` — AgentMessenger: publish/subscribe на event topics.
- Topics: `agent.<id>.proposal`, `agent.<id>.critique`, `council.vote`.
- Activity journal extension: agent messages logged with correlation ID.

**Метрики:**
- Message delivery latency ≤ 50 ms (in-process).
- Journal append ≤ 10 ms.

**Риски:** event storm (too many messages) (mitigation: rate limit per agent); message loss on crash (mitigation: persistent journal).

**Зависимости:** AGENT-01, OBS-01.

**Приёмка:** pytest tests/test_agents_messaging.py.

### 15.4. SANDBOX-01 — Windows AppContainer/restricted token for Python plugins — P1, PROPOSED

**Постановка:** legacy Plugin System v1.2 isolated_process — это граница процесса, не OS sandbox. Phase D поднимает до OS-level: Windows AppContainer + restricted token для сторонних Python-плагинов. Filesystem access ограничен whitelist путями, network — whitelist хостов, registry — read-only.

**Архитектурный набросок:**
- `core/plugins/sandbox_windows.py` — SandboxWindows: launches plugin process in AppContainer with restricted token.
- Whitelist config: `data/plugins/sandbox/<plugin_id>.json` — filesystem paths, network hosts, registry keys.
- Fallback: если AppContainer unavailable (older Windows), fallback to existing isolated_process with warning.

**Метрики:**
- Sandbox overhead ≤ 100 ms startup.
- Filesystem access outside whitelist: blocked 100%.
- Network access outside whitelist: blocked 100%.

**Риски:** AppContainer API complexity; plugin compatibility (some plugins need broader access); Windows version requirements (Win10+).

**Зависимости:** SEC-01, PLUG-01.

**Приёмка:** pytest tests/test_sandbox_windows.py; negative tests: plugin tries to read outside whitelist → blocked.

### 15.5. SANDBOX-02 — Linux namespaces + seccomp — P2, PROPOSED

**Постановка:** аналог SANDBOX-01 для Linux: namespaces (mount, network, PID) + seccomp filter.

**Архитектурный набросок:**
- `core/plugins/sandbox_linux.py` — SandboxLinux: unshare + seccomp filter.

**Метрики:**
- Sandbox overhead ≤ 50 ms startup.
- Filesystem access outside namespace: blocked 100%.
- Syscalls outside seccomp whitelist: blocked 100%.

**Риски:** seccomp filter maintenance; root requirements for some namespaces.

**Зависимости:** SANDBOX-01 (for shared whitelist config).

**Приёмка:** pytest tests/test_sandbox_linux.py.

## 16. Phase E — Marketplace + Autonomous Loop (Q3-Q4 2028)

**Цель фазы:** LOCAL skill marketplace с подписанием/проверкой (не cloud marketplace per ADR-07), autonomous dev loop с checkpoint/restore + user notification на CRITICAL. К концу 2028 пользователь может установить skill из локального marketplace и запустить автономный long-running dev loop.

**Зависимости:** SANDBOX-01/02 DONE, MKT research, AUTO loop design.

### 16.1. MKT-01 — Local skill marketplace with signing/verification — P2, PROPOSED

**Постановка:** LOCAL marketplace (не cloud per ADR-07): skills распространяются как `.drmaicu-skill` архивы с подписью (Ed25519). Verification при установке. Index хранится локально в `data/marketplace/index.json`.

**Архитектурный набросок:**
- `core/marketplace/index.py` — LocalIndex: scans `data/marketplace/skills/`, verifies signatures.
- Skill package format: tar.gz with `skill.md`, `tool.schema.json`, `manifest.json` (with signature).
- Signing keys: user generates keypair, public key stored in `data/marketplace/pubkeys/`.
- Install: `POST /api/marketplace/install` with package path → verify signature → extract to `data/skills/`.

**Метрики:**
- Signature verification ≤ 50 ms.
- Install latency ≤ 1s (typical skill ≤ 100 KB).
- Verification failure rate: 0 false positives.

**Риски:** signature key compromise (mitigation: user can revoke keys); malicious skill bypasses signature (mitigation: SANDBOX-01/02 isolates execution).

**Зависимости:** SKILL-01, SANDBOX-01/02, ADR-07 (local only).

**Приёмка:** pytest tests/test_marketplace_install.py; negative tests: tampered package → rejected.

### 16.2. MKT-02 — Skill provenance & supply-chain integrity — P3, PROPOSED

**Постановка:** для каждого skill хранится provenance: author, signature, install date, source path. Audit trail в `data/marketplace/audit.jsonl`.

**Архитектурный набросок:**
- `core/marketplace/provenance.py` — ProvenanceTracker: append-only audit log.
- Integration with activity journal (OBS-01).

**Метрики:**
- Audit log append ≤ 10 ms.
- Provenance lookup ≤ 50 ms.

**Риски:** audit log growth (mitigation: rotation per legacy activity journal pattern).

**Зависимости:** MKT-01, OBS-01.

**Приёмка:** pytest tests/test_marketplace_provenance.py.

### 16.3. AUTO-01 — Autonomous long-running dev loop — P2, PROPOSED

**Постановка:** autonomous loop — агент работает над задачей часами: берёт следующий ID из ROADMAP → планирует → кодит → тестирует → коммитит в branch → уведомляет user на CRITICAL. Checkpoint/resume per AGENT-02. User может приостановить/возобновить.

**Архитектурный набросок:**
- `core/auto/loop.py` — AutonomousLoop: state machine PLANNING → CODING → TESTING → COMMITTING → NOTIFYING → next task.
- Picks tasks from ROADMAP (only OPEN, P1/P2).
- CRITICAL actions (push, merge, deploy) → pause + user notification.
- Checkpoint every 5 tasks.

**Метрики:**
- Tasks completed per hour ≥ 2 (local model).
- CRITICAL actions per day ≤ 5 (most tasks autonomous, CRITICAL asks user).
- Loop resume ≤ 5s after restart.

**Риски:** loop drift (agent works on wrong task) (mitigation: task ID validation); resource exhaustion (mitigation: VRAM/RAM monitor, pause on threshold); user notification spam (mitigation: batch notifications).

**Зависимости:** AGENT-01, AGENT-02, VIBE-01, PATCHMASTER, repos plugin (for branch/commit).

**Приёмка:** pytest tests/test_auto_loop.py; e2e: user starts autonomous loop → agent works 1 hour → completes 2 tasks → notifies user on CRITICAL.

### 16.4. AUTO-02 — Edge deployment & remote agent mode — DEFERRED per ADR-08

**Постановка:** edge deployment (drmAIcu на Raspberry Pi / mini PC) + remote agent mode (control from phone). Отложено per ADR-08 (большой rewrite не утверждён). Открывается только после решения владельца.

**Риски:** hardware constraints (VRAM); network security (remote access); UX for mobile.

**Зависимости:** AUTO-01, ADR-08 (требуется решение владельца).

## 17. Новые архитектурные решения ADR-09..16 (детализация)

Полная таблица новых ADR, добавленных в редакции 3.0. Строки также добавлены в legacy §9 матрицу (см. точечную вставку). Здесь — детализация с обоснованием, рисками, owner и датой.

### ADR-09 — Local-first routing policy

| Поле | Значение |
|---|---|
| Решение | Локальная модель (Ollama / LM Studio / Strata / Bionic) по умолчанию; cloud API — только fallback или явный выбор пользователя |
| Обоснование | Запрос пользователя; data sovereignty; cost control; offline capability |
| Риски | Capability gap для задач, требующих GPT-4-level reasoning; latency на слабом железе |
| Mitigation | VIBE-02 multi-model orchestration для сложных задач; LLM-ROUTER-03 failover chain при нехватки локальных ресурсов |
| Owner | Пользователь (решение 28.11.2026) |
| Дата | 28.11.2026 |
| Статус | PROPOSED; открывается в Phase B после AI-02 |

### ADR-10 — MCP bidirectional integration

| Поле | Значение |
|---|---|
| Решение | drmAIcu подключает внешние MCP-servers как плагины И экспонирует свой Capability Gateway как MCP-server для IDE (Cursor, Claude Desktop, Cline) |
| Обоснование | Экосистема MCP быстро растёт; reuse готовых tools (filesystem, playwright, git); интеграция с IDE расширяет аудиторию |
| Риски | Auth bridging complexity; permission sync между MCP и Capability Gateway; malicious MCP-server |
| Mitigation | MCP-04 auth & permission bridging; SANDBOX-01/02 для сторонних MCP-servers; default CRITICAL для всех MCP tools |
| Owner | Пользователь |
| Дата | 28.11.2026 |
| Статус | PROPOSED; требуется MCP-01..04 в Phase B |

### ADR-11 — Markdown-first skills над Plugin System v1.2

| Поле | Значение |
|---|---|
| Решение | Skills — это `data/skills/<name>/skill.md` (markdown инструкции) + `tool.schema.json` (capability refs); Python-плагины v1.2 остаются для low-level tools |
| Обоснование | Vibe-coding simplicity: `.md` пишется быстрее, чем Python; пользователь без Python-опыта может создавать skills; LLM читает markdown лучше, чем код |
| Риски | Less power than Python plugins; markdown injection; schema mismatch |
| Mitigation | Skills вызывают capabilities через существующий Capability Gateway (не прямой код); schema validation при load; SANDBOX для сторонних skills |
| Owner | Пользователь |
| Дата | 28.11.2026 |
| Статус | PROPOSED; не отменяет ADR-07 (marketplace вне v1.0) |

### ADR-12 — Capability-aware vibe router

| Поле | Значение |
|---|---|
| Решение | Router выбирает модель по матрице: capability задачи + текущая quota + cost + VRAM-availability + исторический success-rate; local-first по умолчанию |
| Trigger для switching | Только cloud quota 429 (решение пользователя 28.11.2026); внутри local переключения НЕ происходит автоматически |
| Обоснование | Оптимальный выбор модели под задачу; предсказуемый quota usage; пользователь сохраняет контроль |
| Риски | Routing latency; matrix maintenance; matrix staleness |
| Mitigation | LLM-ROUTER-01 matrix с auto-update; matrix lookup ≤ 5 ms; matrix refresh every N tasks |
| Owner | Пользователь |
| Дата | 28.11.2026 |
| Статус | PROPOSED; LLM-ROUTER-01..04 в Phase C |

### ADR-13 — OS automation + local VLM для Computer Use

| Поле | Значение |
|---|---|
| Решение | Действия на экране через pyautogui/pyperclip/win32api/xdotool под управлением локального LLM + Qwen2-VL (или LLaVA-NeXT) для визуальной валидации перед CRITICAL; cloud CUA — опциональный fallback |
| Обоснование | Гибкая автоматизация + визуальная валидация перед CRITICAL = безопасность; полностью local по умолчанию |
| Риски | VLM inference cost (VRAM); OCR accuracy на русском; wrong coordinates causing wrong actions |
| Mitigation | SCREEN-04 validation gate (VLM pre-check перед CRITICAL); SCREEN-02 OCR для текста; SCREEN-01 screenshot cache |
| Owner | Пользователь |
| Дата | 28.11.2026 |
| Статус | PROPOSED; SCREEN-01..04 в Phase C |

### ADR-14 — Hybrid local ASR

| Поле | Значение |
|---|---|
| Решение | faster-whisper medium для потока (low-latency, low-VRAM) + large-v3 для финальной транскрипции сложных запросов + cloud fallback (Groq Whisper) при overload |
| Обоснование | Low latency для live-режима + high accuracy для финала; полностью local по умолчанию |
| Риски | VRAM contention с LLM; Russian WER на технических терминах; cloud fallback privacy |
| Mitigation | ASR backend eviction policy (LRU при VRAM ≥ 85%); custom vocabulary injection; явное согласие пользователя для cloud fallback |
| Owner | Пользователь |
| Дата | 28.11.2026 |
| Статус | PROPOSED; VOICE-01 в Phase B |

### ADR-15 — Append-only ROADMAP revision policy

| Поле | Значение |
|---|---|
| Решение | Новые редакции добавляют разделы и ID, не переписывают существующие; документ растёт; navigation index в шапке обязателен |
| Обоснование | Сохранение размышлений предыдущих агентов; audit trail; предсказуемость для новых агентов |
| Риски | Документ растёт бесконечно; устаревшие разделы вводят в заблуждение |
| Mitigation | Navigation index в шапке (см. «Навигация по редакции 3.0»); устаревшие разделы помечаются «(legacy)» или «(deprecated)» но не удаляются; DOC-01 гигиена документации |
| Owner | Пользователь |
| Дата | 28.11.2026 |
| Статус | PROPOSED; применяется с редакции 3.0 |

### ADR-16 — Cloud quota tracking & failover chain

| Поле | Значение |
|---|---|
| Решение | Трекинг дневных/недельных лимитов cloud free-tier по провайдерам (Groq 30k tok/h + 14.4k req/day, OpenRouter, Together, HF, Gemini); failover chain local → cloud free → cloud paid |
| Обоснование | Максимизация free-tier usage; предсказуемый fallback; cost control |
| Риски | Quota limits меняются провайдерами; tracking accuracy; cost runaway с paid |
| Mitigation | LLM-ROUTER-02 quota tracker с auto-refresh (X-RateLimit headers); daily cost cap user-set; no silent fallback to paid |
| Owner | Пользователь |
| Дата | 28.11.2026 |
| Статус | PROPOSED; LLM-ROUTER-02/03 в Phase C |

## 18. Метрики и наблюдаемость нового поколения

Таблица 10 ключевых метрик Phase B-E. Все метрики — local-collected, export без raw secrets (per legacy OBS-01 и STORAGE_CONTRACT §6). Интеграция с legacy OBS-01 — все Vision 4.x события попадают в существующий structured event system.

| Метрика | Что измеряет | Цель (Phase B → Phase E) | Источник | Интеграция с legacy |
|---|---|---|---|---|
| `local_model_utilization_rate` | % задач, выполненных локальной моделью | 80% (B) → 90% (C) → 95% (E) | `agent_engine` log + `router/failover.py` | OBS-01 structured events |
| `cloud_quota_burn_rate` | Tokens/hour per provider (для free-tier трекинга) | < 30k tok/h (Groq free) | `router/quota_tracker.py` | OBS-01 + provider API headers |
| `voice_e2e_latency_p50` | ASR + LLM + TTS end-to-end latency | 1500 ms (B) → 1000 ms (C) → 800 ms (E) | `voice/loop.py` timestamps | OBS-01 |
| `voice_e2e_latency_p95` | Tail latency voice loop | 4000 ms (B) → 3000 ms (C) → 2500 ms (E) | `voice/loop.py` timestamps | OBS-01 |
| `asr_wer` | Word Error Rate (Russian test set) | 12% (B) → 8% (C) → 6% (E) | ASR test fixtures (Common Voice RU) | OBS-01 (test runs logged) |
| `computer_use_success_rate` | % successful screen actions (без wrong-element) | 60% (C) → 75% (D) → 90% (E) | `screen/validation_gate.py` log | OBS-01 |
| `vibe_first_iteration_success` | % tasks done without retry | 40% (C) → 55% (D) → 75% (E) | `vibe/loop.py` task outcomes | OBS-01 |
| `skill_execution_latency_p50` | Skill load + first tool call latency | 200 ms (B) → 100 ms (C) → 80 ms (E) | `skills/loader.py` + `executor.py` | OBS-01 |
| `mcp_tool_call_latency_p50` | MCP round-trip latency | 150 ms (B) → 100 ms (C) → 60 ms (E) | `mcp/client.py` + `mcp/server.py` | OBS-01 |
| `vram_budget_utilization` | % VRAM used by loaded models (LLM + ASR + VLM + TTS) | < 85% sustained | `Footer.tsx` (existing) + new model registry | существующая метрика из Footer |

Дополнительно: `quota_exceeded_events_per_day` (cloud 429 count per provider), `auto_loop_tasks_per_hour` (Phase E), `sandbox_violations_blocked` (Phase D).

Все метрики:
1. Локально собираются, не покидают машину.
2. Export без raw secrets (per STORAGE_CONTRACT §6).
3. Bounded retention (extension of legacy OBS-01 retention).
4. Visible в UI (расширение Footer.tsx и/или новая вкладка «Метрики»).
5. Не выдумываются: каждое значение — из реального лога/измерения.

## 19. Совместимость с контрактами Phase A

Vision 4.x — это эволюция, не rewrite (per ADR-08). Все контракты Phase A сохраняются без ослабления. Ниже — явные гарантии.

### 19.1. PATCHMASTER

- **Не меняется.** AI-правки исходников только через `patch_engine.apply_patch` с `expected_sha`, `TX_LOCK`, two-phase atomic commit.
- VIBE-01 vibe-coding loop применяет код ТОЛЬКО через PATCHMASTER.
- VIBE-03 self-heal выполняет rollback через PATCHMASTER atomic rollback.
- AUTO-01 autonomous loop коммитит через repos plugin (WRITE confirmation) — НЕ напрямую.

### 19.2. Plugin System v1.2 policy

- **Не ослабляется.** READ auto, WRITE confirm, CRITICAL separate confirm.
- Single-use confirmation tokens, TTL 15 мин, params-hash — не меняются.
- Skills layer (SKILL-01..04) — надстройка: skills вызывают capabilities через существующий Capability Gateway, не напрямую.
- MCP adapter (MCP-01..04) — новый тип плагина; READ/WRITE/CRITICAL policy сохраняется; default CRITICAL для всех MCP tools.
- `repos.sync` auto-исключение (ADR-02) — НЕ расширяется на новые ID.

### 19.3. Capability Gateway

- **Расширяется**, не заменяется.
- Новые capabilities: `voice.asr.stream`, `voice.tts.speak`, `voice.loop.start`, `skill.execute`, `mcp.tool.call`, `screen.capture`, `screen.click`, `screen.type`, `screen.focus_window`, `router.select`, `router.quota.get`, `vibe.loop.run`, `agent.council.run`, `sandbox.launch`.
- Все новые capabilities проходят через READ/WRITE/CRITICAL policy.
- WRITE/CRITICAL — через существующий confirmation UI.

### 19.4. Browser-origin guard

- **Не ослабляется** для mutating API из браузера.
- MCP-transport HTTP/SSE — отдельный endpoint с token auth (не browser-origin).
- MCP-server export (MCP-02) — auth via local token, scoped, TTL 1h.

### 19.5. ADR-01..08 — все сохраняются

| ADR | Статус в Vision 4.x |
|---|---|
| ADR-01 (PATCHMASTER единственный механизм) | Сохраняется, не меняется |
| ADR-02 (sync auto — только repos.sync) | Сохраняется, НЕ расширяется на новые ID |
| ADR-03 (Update Manager отделён от Sync) | Сохраняется |
| ADR-04 (docs в docs/, корень только README) | Сохраняется; новые docs (если нужны) — в `docs/vision4x/` |
| ADR-05 (ROADMAP — единый план; HANDOFF — правила) | Сохраняется; редакция 3.0 — umbrella над 1.6 |
| ADR-06 (GitHub App DEFERRED) | Сохраняется, не предлагать заново |
| ADR-07 (Marketplace вне v1.0) | Сохраняется; Phase E MKT-01 — LOCAL skill marketplace, не cloud |
| ADR-08 (Большой rewrite не утверждён) | Сохраняется; Vision 4.x — эволюция, не rewrite |

### 19.6. STORAGE_CONTRACT v1.0

- Для новых хранилищ применяется с самого начала:
  - `data/skills/registry.json` — schema_version=1, atomic replace, fault-injection tests.
  - `data/voice/state.json`, `data/voice/config.json`, `data/voice/quota.json` — schema_versioned.
  - `data/mcp/servers.json`, `data/mcp/auth_tokens.json` — schema_versioned, TTL enforcement.
  - `data/router/matrix.json`, `data/router/quota.json`, `data/router/config.json` — schema_versioned.
  - `data/screen/cache/` — LRU with bounded size, no secrets.
  - `data/vibe/tasks/<task_id>.json` — schema_versioned, atomic per task.
  - `data/agents/council/<task_id>.json`, `data/agents/long_loop/<task_id>/checkpoint_<n>.json` — schema_versioned, atomic.
  - `data/marketplace/index.json`, `data/marketplace/audit.jsonl`, `data/marketplace/pubkeys/` — schema_versioned, append-only audit.
- Все новые хранилища проходят fault-injection tests per STORAGE_CONTRACT §9.
- Secrets — отдельно от logs (per STORAGE_CONTRACT §6).

### 19.7. HANDOFF правила

- Сохраняются ВСЕ.
- В частности: «Не придумывай ничего. Не пытайся обмануть. Только реальный рабочий код!» — Vision 4.x ID только с реальным code, pytest/tsc/build passes.
- Документация обновляется каждый коммит (legacy §4 чек-лист).
- `docs/CHANGELOG.md` — CRLF, править только python-скриптом с `newline=''`.
- Тест `tests/test_docs_hygiene.py` запрещает ручные переносы строк внутри абзацев документации.

### 19.8. CI

- Существующий `.github/workflows/ci.yml` расширяется (не переписывается):
  - pytest tests (incl. новые Vision 4.x tests) — Ubuntu + Windows.
  - npm typecheck + build — Ubuntu.
  - Frontend regression suite (после legacy CI-01).
  - Новые job: `voice-asr-test` (если GPU available, иначе skip with reason).
  - Новые job: `local-llm-test` (если Ollama available, иначе skip).
- Никаких реальных API-ключей и сетевых расходов в CI (legacy CI-02 правило).

## 20. Definition of Done для Vision 4.x ID (расширение legacy §10)

Для каждого нового ID (`VOICE-*`, `SKILL-*`, `MCP-*`, `SCREEN-*`, `LLM-ROUTER-*`, `VIBE-*`, `AGENT-*`, `SANDBOX-*`, `MKT-*`, `AUTO-*`) обязательно:

1. **Архитектурный набросок** в ROADMAP (в соответствующем §13-§16): module path, классы/функции, integration points с legacy. Минимум — `core/<domain>/<module>.py` + `api/routes_<domain>.py` + `src/hooks/use<Domain>.ts`.

2. **Метрики приёмки** — конкретные числа (latency p50/p95, success rate, VRAM budget, WER %), не water формулировки типа «улучшить UX». Метрики из §18.

3. **Local-first validation** — тест на локальной модели без cloud. Если cloud используется — отдельный marked test, явно помеченный `@pytest.mark.cloud`.

4. **Backward compatibility с Phase A** — `python -m pytest tests -q` проходит (300+ passed без регрессий), `npm run typecheck` + `npm run build` проходят, frontend regression suite (после CI-01) проходит.

5. **Rollback path** — `patch_engine.apply_patch` с `expected_sha`; backups; crash recovery journal; явный откат. Для VIBE-01 self-heal: PATCHMASTER atomic rollback.

6. **Risks & mitigations** — минимум 3 риска с mitigation strategies. Риски из ADR-09..16 применяются к связанным ID.

7. **Dependencies** — список ID, от которых зависит; список ID, которые от него зависят. Зависимости от Phase A (PLUG-01, AI-01, AI-02, AI-03, AI-04, SEC-01, STORE-01, OBS-01) — обязательны и должны быть DONE.

8. **STORAGE_CONTRACT compliance** — для новых persistence: `schema_version`, atomic replace (temp → fsync → os.replace), fault-injection tests (crash before fsync, corrupted JSON, parallel write, unknown schema).

9. **Security review** — для WRITE/CRITICAL capabilities: отрицательные тесты на injection, replay, expired confirmation, params change, prompt injection from tool output. Browser-origin guard не ослабляется.

10. **Документация** — обновляются:
    - `docs/ROADMAP.md` (этот файл) — статус ID меняется с PROPOSED → DOING → REVIEW → DONE.
    - `docs/ARCHITECTURE.md` — если новый компонент (Voice, Skills, MCP, Screen, Router, Vibe, Agents, Sandbox, Marketplace, Auto).
    - `docs/CHANGELOG.md` — новая секция `## vX.Y.Z Model (Текущая) — ДД.ММ.ГГГГ`, CRLF, править python-скриптом с `newline=''`.
    - `docs/USER_GUIDE.md` — если user-facing.
    - `version.py` + `package.json` синхронно (legacy §4 чек-лист).

11. **Передача** — запись в журнале §21 (Vision 4.x handoff log) по расширенному шаблону:

```text
Дата / исполнитель:
ID / статус:
Базовая версия / ветка / SHA:
Local model used / VRAM budget / cloud quota impact:
Проблема и доказательство:
Изменённые файлы / patch_id / PR:
Проверки (команда, exit, среда, SHA):
Не проверено / ограничения:
Решения и причины:
Откат / восстановление:
Следующая задача и зависимость:
```

12. **Append-only ROADMAP** — статус ID меняется в этом файле; новые записи в журнале §21; никакие существующие записи не переписываются (per ADR-15).

### 20.1. Статусы Vision 4.x ID

Новые статусы (расширение legacy §1 статусов):
- **PROPOSED** — предложено в ROADMAP, но зависимости от Phase A не закрыты.
- **OPEN** — зависимости закрыты, готова к работе.
- **AUDIT** — сначала собрать доказательства (extension of legacy AUDIT).
- **DOING** — указать исполнителя и scope.
- **BLOCKED** — причина.
- **REVIEW** — патч готов, не принят.
- **DONE** — проверено по критериям §20 и указаны доказательства.
- **DEFERRED** — отложено решением владельца (например, AUTO-02 per ADR-08).

### 20.2. Приоритеты Vision 4.x ID

Расширение legacy приоритетов:
- **P0** — риск потери данных/секретов или обхода полномочий (apply to: SANDBOX-*, MKT-02 security, MCP-04 auth).
- **P1** — корректность и надёжность основной функциональности (apply to: VOICE-01, VOICE-03, VOICE-04, SKILL-01, SKILL-02, MCP-01, MCP-04, SCREEN-01, SCREEN-03, SCREEN-04, LLM-ROUTER-01, LLM-ROUTER-02, LLM-ROUTER-03, LLM-ROUTER-04, VIBE-01, SANDBOX-01).
- **P2** — поддерживаемость/UX (apply to: VOICE-02, VOICE-05, SKILL-03, SKILL-04, MCP-02, MCP-03, SCREEN-02, VIBE-02, AGENT-01, AGENT-02, SANDBOX-02, MKT-01, AUTO-01).
- **P3** — улучшение после стабилизации (apply to: AGENT-03, MKT-02, AUTO-02 [DEFERRED]).

## 21. Журнал передачи — Vision 4.x (продолжение legacy §10 журнала)

Расширение legacy журнала передачи (§10). Существующие записи (BASE-3193, DOC-BOOT от 27.11.2026) сохранены в legacy §10. Здесь — новые записи для Vision 4.x ID. Шаблон — см. §20.1 расширенный (с полями local model / VRAM / cloud quota).

| Дата | ID | Статус | Базовая версия / SHA | Исполнитель / agent | Итог / следующий шаг |
|---|---|---|---|---|---|
| 28.11.2026 | VISION-3.0-INIT | PROPOSED | 3.19.8 / caddada | planning agent | Редакция 3.0 umbrella добавлена: §12 Vision 4.x umbrella, §13 Phase B (VOICE-01..05, SKILL-01..04, MCP-01..04), §14 Phase C (SCREEN-01..04, LLM-ROUTER-01..04, VIBE-01..03), §15 Phase D (AGENT-01..03, SANDBOX-01..02), §16 Phase E (MKT-01..02, AUTO-01..02), §17 ADR-09..16 детализация, §18 метрики (10 KPI), §19 совместимость с Phase A контрактами, §20 DoD расширение, §21 журнал. Все legacy §0-§11 и ADR-01..08 сохранены без правок; 3 точечные вставки: §0 указатель на Vision 4.x, §9 строки ADR-09..16, §10 строка VISION-3.0-INIT. Следующий: открытие VOICE-01 после завершения PLUG-01 и AI-01 Phase A. Local model used: N/A (planning only). VRAM budget: N/A. Cloud quota impact: N/A. |

### 21.1. Шаблон записи Vision 4.x передачи (копировать для каждой задачи)

```text
Дата / исполнитель:
ID / статус:
Базовая версия / ветка / SHA:
Local model used (model_id, provider):
VRAM budget (peak GB, sustained GB):
Cloud quota impact (tokens used, provider):
Проблема и доказательство:
Изменённые файлы / patch_id / PR:
Проверки (команда, exit, среда, SHA):
Не проверено / ограничения:
Решения и причины:
Откат / восстановление:
Следующая задача и зависимость:
```

### 21.2. Правила ведения журнала Vision 4.x

1. **Append-only.** Записи добавляются, не переписываются (per ADR-15).
2. **Каждая запись самодостаточна.** Новый исполнитель по записи определяет что сделано, чем проверено, что мержить, что проверить локально.
3. **Local model / VRAM / cloud quota — обязательные поля** для Vision 4.x ID (не для legacy Phase A ID).
4. **Не проверено / ограничения — явное поле.** Незапущенное помечать NOT RUN; нельзя подменять прогон чтением кода (legacy правило).
5. **CI относится к конкретному SHA.** Запись указывает SHA, на котором прошла проверка.
6. **Откат / восстановление — явное поле.** Для VIBE-01 self-heal, PATCHMASTER rollback path.
7. **GitHub main не менять напрямую агентом.** PR или штатная локальная Sync владельцем (legacy правило).

---

## Историческая справка по редакции 3.0

Редакция 3.0 umbrella подготовлена 28.11.2026 planning agent-ом по запросу пользователя. Все ответы пользователя на 8 уточняющих вопросов зафиксированы:
- Редакция: 3.0 umbrella (большая переработка структуры, legacy как Phase A).
- Триггеры роутера: только Cloud quota 429 (решение пользователя; зафиксировано в ADR-12).
- MCP роль: Bidirectional (ADR-10).
- ASR стек: Hybrid local — faster-whisper medium + large-v3 + cloud fallback (ADR-14).
- Computer Use: OS automation + local VLM (ADR-13).
- Skills формат: Markdown-first (ADR-11).
- Vibe router: Capability-aware (ADR-12).
- Горизонт: 24 месяца, 5 фаз A-E (2027-2028).

Редакция 3.0 НЕ отменяет редакцию 1.6 и НЕ открывает новые ID автоматически. Все Vision 4.x ID имеют статус PROPOSED до закрытия зависимостей Phase A. Первая задача Phase B — VOICE-01 — открывается только после DONE PLUG-01 и AI-01 Phase A.

Для исполнителя: прочитай этот файл целиком (§0-§21), затем `docs/HANDOFF.md`, `docs/ARCHITECTURE.md`, `docs/STORAGE_CONTRACT.md`, последние записи `docs/CHANGELOG.md`. Сверь текущий HEAD, CI и статусы. После задачи обнови ROADMAP (статус ID в соответствующем §13-§16 + запись в журнале §21).
