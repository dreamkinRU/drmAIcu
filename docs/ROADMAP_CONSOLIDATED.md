# drmAIcu — консолидированный план развития (ROADMAP_CONSOLIDATED)

> **Редакция:** 1.0 · 28.11.2026 · **Собран из:** `docs/roadmap/ROADMAP_z.md`, `docs/roadmap/ROADMAP_chatgpt.md`, `docs/roadmap/ROADMAP_claude.txt`, `docs/roadmap/ROADMAP_kimi.md`, `docs/roadmap/ROADMAP_mistral.md` + `docs/ROADMAP.md` (редакция 1.11). `docs/roadmap/HANDOFF.md` признан устаревшим (актуальное — в `docs/HANDOFF.md`) и не участвует. `docs/ROADMAP.md` остаётся рабочим оперативным планом и этим PR не изменяется. Append-only: новые записи добавляются вниз, существующие не переписываются (ADR-15).

## 0. Как читать этот документ

- Задачи имеют сквозную нумерацию `R-001…R-161`; соответствие оригинальным ID источников — в [Приложении A](#приложение-a-маппинг-r-xxx--оригинальные-id).
- ADR-01…ADR-16 сохраняют свои номера и живут в [реестре](#2-adr-реестр-adr-01-16).
- **Статусы:** DONE / REVIEW / OPEN / AUDIT / DOING / BLOCKED / PROPOSED / DEFERRED. Все задачи Vision 4.x (Phase B–E) имеют статус PROPOSED и запускаются только после закрытия зависимостей Phase A.
- **Приоритеты:** P0 (риски данных/безопасности) / P1 (ядро) / P2 (поддержка/UX) / P3 (улучшения). При расхождении источников берётся наивысший.
- **Конфликты источников:** если 2+ источника согласны — берётся их формулировка; если большинства нет — все варианты приводятся дословно как альтернативы (см. §12).
- Фазы B–E даны без дат (статус PROPOSED); порядок фаз фиксирован, кварталы — ориентир, не обещание.

## 1. Vision, целевое состояние и архитектурные принципы

**Главная цель (все источники согласны):** превратить drmAIcu в полностью Local-First AI Workstation — персональную AI-среду, которая понимает задачи пользователя, выбирает подходящую локальную модель, использует локальные документы и инструменты, выполняет действия на ПК, ведёт голосовой диалог и помогает с кодом. Безопасность, наблюдаемость и тестируемость — встроенные свойства, а не надстройки.

**Принципы Vision 4.x (8 шт., все источники согласны):**
1. **Local-first по умолчанию.** Любая задача выполняется локальной моделью (Ollama / LM Studio / Strata / Bionic). Облачный API — только fallback-цепочка при исчерпании ресурсов (ADR-09, ADR-16). Локальные данные не покидают машину без явного согласия.
2. **Capability-gated autonomy.** READ — автоматически; WRITE — через confirmation contract (single-use token, TTL 15 мин, params-hash); CRITICAL — отдельное подтверждение. Автономного режима по умолчанию НЕТ.
3. **Voice как первоклассный интерфейс.** Голосовой ввод через локальный гибридный ASR (faster-whisper + large-v3, ADR-14) и локальный TTS (Piper/Kokoro); текстовый ввод — как fallback.
4. **Skills как markdown-first extension.** Навыки агента — это `.md` манифесты (инструкции + `tool.schema.json`), а не Python-код (ADR-11). Python-плагины v1.2 остаются для low-level tools; skills вызывают capabilities через Capability Gateway.
5. **MCP bidirectional.** drmAIcu подключает внешние MCP-servers как плагины И экспонирует свой Capability Gateway как MCP-server для внешних IDE (Cursor, Claude Desktop, Cline) — ADR-10.
6. **Computer Use через OS automation + local VLM.** Действия на экране (pyautogui/pyperclip/win32api) под управлением локального LLM; визуальная валидация перед CRITICAL-шагами через Qwen2-VL (ADR-13). Cloud CUA — опциональный fallback.
7. **Capability-aware vibe router.** Выбор модели под задачу по матрице capability + текущая quota + cost + VRAM + исторический success-rate (ADR-12). Переключение внутри local — НЕ автоматическое, только по cloud quota 429 (решение владельца 28.11.2026).
8. **Append-only ROADMAP.** Новые редакции добавляют разделы и ID, не переписывая существующие (ADR-15).

**Ключевые свойства продукта (дополнение):** Local-First · Cloud-Optional · Model-Agnostic · Task-Oriented · Observable · Permission-Governed · Recoverable · Extensible.

**Целевое состояние к концу Phase E (все источники согласны):** полностью автономный голосовой агент на локальных моделях, который: принимает голосовые команды (ASR local, WER ≤ 6%); отвечает голосом (TTS local, p95 ≤ 800 ms); читает экран и файлы ПК (VLM local Qwen2-VL + OS automation + OCR); выполняет vibe-code задачи (loop с capability-aware router, first-iteration success ≥ 75%); переключается между моделями по capability + quota + VRAM (failover chain local → cloud free → cloud paid); сохраняет контекст через skills и memory (markdown-first, schema_versioned); выполняет действия с CRITICAL-уровнем только через confirmation UI (single-use tokens TTL 15 мин); работает в OS-sandbox для сторонних Python-плагинов; проходит regression tests Phase A без регрессий (300+ tests + Vision 4.x tests).

**Референсная архитектура (ASCII, источник claude):**

```text
Микрофон -> [VAD] -> [STT] ----
Текст/CLI/GUI ---------------->  [ORCHESTRATOR / Agent loop] <-> [Memory/RAG]
                                          |        |
                              [SKILLS] ---+        +--- [ROUTER] --> Local backends (llama.cpp / Ollama / LM Studio)
                                          |                    \--> Cloud (опционально, через API-ключи)
                              [MCP CLIENT]                     |
                                  |                         [Quota Ledger] (учёт лимитов, SQLite)
        MCP-серверы: fs, screen/ui, shell, browser, git, ...
                                          |
                            [EVENT BUS] -> Live Trace (TUI/WebUI/JSONL) -> [TTS] -> Динамики
                            [SAFETY LAYER]: политики, подтверждения, песочница, журнал, kill-switch
```

**Модули (пакеты Python):** `core/` (agent loop, события), `router/`, `backends/`, `voice/`, `skills/`, `mcp_servers/`, `safety/`, `memory/`, `ui/`, `vibe/` (режим вайб-кодинга), `eval/`.

## 2. ADR-реестр (ADR-01..16)

### 2.1. Сводная таблица

| ADR | Решение | Статус |
|---|---|---|
| ADR-01 | PATCHMASTER — единственный механизм AI source edits | Задано ранее; не менять |
| ADR-02 | Sync auto — исключение только `repos.sync`; остальные WRITE — confirm | Решено владельцем 26.11.2026 |
| ADR-03 | Update Manager отделён от Sync, только official fast-forward | Действующий контракт |
| ADR-04 | Документы в `docs/`, корень только README | Действующее правило; root AGENTS.md не добавлять без согласования |
| ADR-05 | ROADMAP — единый оперативный план; HANDOFF — правила/история передачи | Предложено; принимается патчем |
| ADR-06 | GitHub App / PR-Issues manager (бывший этап 6) | DEFERRED; не предлагать заново без новой инициативы |
| ADR-07 | Marketplace, автономный WRITE, удалённая публикация плагинов | Вне v1.0; требуется отдельное решение |
| ADR-08 | Большой rewrite, переход на БД, контейнеризация, удалённый доступ | Не утверждён; сначала доказать ценность и оценить риски |
| ADR-09 | Local-first routing: локальная модель по умолчанию; cloud — только fallback или явный выбор пользователя | PROPOSED; открывается в Phase B после AI-02 |
| ADR-10 | MCP bidirectional: внешние MCP-servers как плагины + Capability Gateway как MCP-server для внешних IDE | PROPOSED; требуется MCP-01..04 в Phase B |
| ADR-11 | Markdown-first skills над Plugin System v1.2: `data/skills/<name>/skill.md` + `tool.schema.json`; Python-плагины остаются low-level | PROPOSED; не отменяет ADR-07 (marketplace вне v1.0) |
| ADR-12 | Capability-aware vibe router: выбор по capability + quota + cost + VRAM + success-rate; local-first; переключение внутри local — только по cloud quota 429 (решение владельца 28.11.2026) | PROPOSED; LLM-ROUTER-01..04 в Phase C |
| ADR-13 | OS automation + local VLM для Computer Use: pyautogui/pyperclip/win32api/xdotool под локальным LLM + Qwen2-VL (или LLaVA-NeXT) для визуальной валидации перед CRITICAL; cloud CUA — опциональный fallback | PROPOSED; SCREEN-01..04 в Phase C |
| ADR-14 | Hybrid local ASR: faster-whisper medium для потока (low-latency, low-VRAM) + large-v3 для финальной транскрипции сложных запросов + cloud fallback (Groq Whisper) при overload | PROPOSED; VOICE-01 в Phase B |
| ADR-15 | Append-only ROADMAP: новые редакции добавляют разделы и ID, не переписывая существующие; документ растёт, navigation index обязателен в шапке | PROPOSED; применяется с редакции 3.0 |
| ADR-16 | Cloud quota tracking & failover chain: трекинг дневных/недельных лимитов free-tier по провайдерам (Groq/OpenRouter/Together/HF/Gemini free) с auto-refresh; цепочка local → cloud free → cloud paid | PROPOSED; LLM-ROUTER-02/03 в Phase C |

### 2.2. Детализация ADR-09..16 (поля: решение / обоснование / риски / mitigation / статус)

- **ADR-09 Local-first routing.** Обоснование: суверенитет запросов пользователя, cost control, offline capability. Риски: capability gap для задач уровня GPT-4, latency на слабом железе. Mitigation: VIBE-02 multi-model orchestration для сложных задач, LLM-ROUTER-03 failover при нехватке локальных ресурсов.
- **ADR-10 MCP bidirectional.** Обоснование: экосистема MCP быстро растёт, reuse готовых tools (filesystem, playwright, git), интеграция с IDE расширяет аудиторию. Риски: auth bridging, синхронизация permissions, malicious MCP-server. Mitigation: MCP-04 auth & permission bridging, SANDBOX-01/02 для сторонних MCP-servers, default CRITICAL для всех MCP tools.
- **ADR-11 Markdown-first skills.** Обоснование: `.md` пишется быстрее кода, пользователь без Python может создавать skills, LLM читает markdown лучше кода. Риски: меньше мощности, чем у Python; markdown injection; schema mismatch. Mitigation: skills вызывают capabilities только через существующий Capability Gateway (не прямой код), schema validation при load, SANDBOX для сторонних skills.
- **ADR-12 Capability-aware vibe router.** Trigger переключения: только cloud quota 429. Внутри local переключения НЕ автоматические. Обоснование: оптимальный выбор модели под задачу, предсказуемое использование quota, контроль cost. Риски: latency роутинга, maintenance матрицы, staleness. Mitigation: LLM-ROUTER-01 матрица с auto-update, lookup ≤ 5 ms.
- **ADR-13 OS automation + local VLM.** Обоснование: гибкая автоматизация + визуальная валидация перед CRITICAL = безопасность; полная локальность по умолчанию. Риски: VRAM cost VLM, OCR accuracy на русском, wrong coordinates → wrong actions. Mitigation: SCREEN-04 validation gate (VLM pre-check перед CRITICAL), SCREEN-02 OCR для текста, SCREEN-01 screenshot cache.
- **ADR-14 Hybrid local ASR.** Обоснование: low latency в live-режиме + high accuracy для финала + полная локальность. Риски: VRAM contention с LLM, русский WER на терминах, privacy cloud fallback. Mitigation: ASR backend eviction (LRU при VRAM ≥ 85%), custom vocabulary injection, явное согласие пользователя для cloud fallback.
- **ADR-15 Append-only ROADMAP.** Обоснование: сохранение истории решений предыдущих агентов, audit trail, предсказуемость для новых агентов. Риски: документ растёт бесконечно, устаревшие разделы вводят в заблуждение. Mitigation: navigation index в шапке, устаревшие разделы помечаются «(legacy)»/«(deprecated)», но не удаляются; DOC-01 hygiene.
- **ADR-16 Cloud quota tracking & failover.** Решение: трекинг дневных/недельных лимитов free-tier по провайдерам (Groq 30k tok/h + 14.4k req/day, OpenRouter, Together, HF, Gemini) с auto-refresh из rate-limit headers; цепочка local → cloud free → cloud paid. Риски: лимиты меняются, tracking accuracy, cost runaway на paid. Mitigation: LLM-ROUTER-02 quota tracker, daily cost cap, НЕТ silent fallback на paid (только opt-in).

## 3. Phase A — операционный backlog (текущая база, v3.19.x) — R-001..R-032

Источник: backlog `docs/ROADMAP.md` ред. 1.11 (§3–8) + дополнения из `docs/roadmap/ROADMAP_mistral.md` (PATCH-03..06, UPD-04/05, GIT-UX-01, OBS-02) и `docs/roadmap/ROADMAP_kimi.md` (SEC-02). Статусы на 28.11.2026 с учётом PR #68–#79.

### 3.1 Updater и Git

| R-ID | Orig | Задача | P | Статус | Примечание |
|---|---|---|---|---|---|
| R-001 | UPD-01 | Текущая версия GitHub отделить от истории: read-model (running/installed/target), journal, верифицированный remote | P1 | DONE | PR #74, v3.19.8, в main |
| R-002 | UPD-02 | Завершение и восстановление: journal, lock, restart identity, фактическая версия frontend, диагностика | P1 | DONE | draft PR #87 (vibe/lane-b-updater-df2011): фактический frontend (dist fingerprint) в versions/state, GET /api/updates/diagnostics, проверка dist при restart (restart_frontend_mismatch); journal/lock/restart identity покрыты тестами |
| R-003 | UPD-03 | Единая история обновлений и патчей | P1 | DONE | draft PR #87: единый read-model GET /api/updates/overview = versions + progress + diagnostics + PATCHMASTER stats (read-only, без process lock); UI мастера обновлений |
| R-004 | UPD-04 | Доп. улучшения Update Manager (по mistral) | P2 | DONE | Lane2 UX (ветка `vibe/lane2-ux-phase-a-df2011`): видимые шаги прогресса (done/active/pending) + прогресс-бар, RU-подписи active_step/операций, block-инструкции «Что делать» для blockers, чип «Доступно обновление» из read-only `overview.update_available` (`core/updater/manager.py`), ConfirmDialog вместо window.confirm; декомпозиция UpdateWizardTab.tsx (35.6→4.7 КБ) в `src/components/updates/`, helpers в `updatePresentation.ts` + тесты |
| R-005 | UPD-05 | Постоянные отчёты Update Manager | P1 | DONE | v3.19.6, в main через PR #75 (из #71) |
| R-006 | UPD-06 | Намеренные локальные удаления vs сохраняемые изменения | P2 | REVERTED | PR #76/#77/#78 смержены, полный откат в PR #79 (v3.19.12, draft); git/Sync пушит удаления как раньше |
| R-007 | GIT-01 | Достоверность Sync и планов (race preview/staging, advisory locks, rebase recovery) | P1 | DONE | Lane C: identity (detached HEAD / no upstream — fail closed), push_verified (upstream==HEAD), race preview/staging + advisory locks подтверждены тестами; ветка vibe/lane-c-git-sync-df2011 |
| R-008 | GIT-UX-01 | UX improvement Sync (по mistral) | P2 | DONE | Lane2 UX: identity-предупреждения (detached HEAD / нет upstream — fail closed из R-007) в Обзоре и RepoInfoCard, preview-кнопка блокируется при warning; read-only `detached` в `repo_status`/`sync_preview` (`plugins/repos/repos_service.py`); RU-подписи шагов Sync, чип «push подтверждён (upstream = HEAD)», aria-live; helpers `src/components/repos/syncPresentation.ts` + `tests/test_ui_presentation.test.mjs` |

### 3.2 PATCHMASTER и хранилища

| R-ID | Orig | Задача | P | Статус | Примечание |
|---|---|---|---|---|---|
| R-009 | PATCH-01 | Проверка итогового состояния: multi-file snapshot вместо check_ts_full по отдельным файлам | P1 | DONE | draft PR #91 (vibe/lane-b-patchmaster-df2011): overlay-snapshot + tsc в preview/test-apply/apply до записи исходников |
| R-010 | PATCH-02 | Stale preview, транзакции, UX: expected_sha из UI, TX_LOCK, восстановление journal/backup | P1 | DONE | draft PR #91: snapshot_id/expected_sha + stale_preview, cross-process file TX_LOCK, journal schema=1, POST /api/patches/recover, ротация с pending recovery |
| R-011 | PATCH-03 | JSON-патчи (patch 173 и др.): diff rev/validate, подпись/хеш в манифесте | P2 | DONE | PR #68 (docs/patches/173.json) |
| R-012 | STORE-01 | Долговечность данных: инвентаризация всех хранилищ, STORAGE_CONTRACT, fsync, retention, backup | P1 | DONE | Lane C: STORAGE_CONTRACT §8.1 инвентаризация (owner+schema, atomic replace, fail closed на unknown schema), ветка vibe/lane-c-store-file-df2011 |
| R-013 | FILE-01 | Безопасность управления файлами: классификация мусора, symlink/reparse, restore при конфликте | P1 | DONE | Lane C: категория link (keep), symlink/reparse отклоняются в delete/archive/restore, restore_conflict с backup, ветка vibe/lane-c-store-file-df2011 |

### 3.3 Безопасность и плагины

| R-ID | Orig | Задача | P | Статус | Примечание |
|---|---|---|---|---|---|
| R-014 | SEC-01 | Карта доверия: аудит всех mutating API, origin/host guard, SSRF, redaction секретов, защита MD-endpoints | P1 | DONE | Lane C: guard централизован в api/shared.py + middleware в main.py (require_origin=True для mutating /api/*), /api/security/audit карта доверия, SSRF validate_url, защита MD-endpoints; ветка vibe/lane-c-sec-df2011 |
| R-015 | SEC-02 | Продолжение линии SEC-01 (по kimi): redaction секретов, журнал, аудит | P1 | DONE | Lane C: redact_text в log() и audit-журнале, секреты только в OS credential store, SSRF-gate покрыт тестами; ветка vibe/lane-c-sec-df2011 |
| R-016 | PLUG-01 | Приёмка Plugin System v1.0: registry, loader, permissions, confirmations, Resource Governor | P1 | DONE | Lane A PLUG-01 (ветка `vibe/lane-a-plug01-df2011`): аудит-покрытие `tests/test_plugins_v1_audit.py`; worker не OS-sandbox (R-060/R-061 — отдельно) |
| R-017 | PLUG-02 | Диагностика и расширяемость плагинов: self-check, health, версионирование манифестов | P2 | DONE | Lane2 (ветка `vibe/lane2-ai-plug-obs-doc-df2011`): `PluginManager.self_check/health_all/manifest_versions` + self-check при старте в `startup_plugins` (событие `plugins.self_check` в core/obs), read-only `api/routes_plugins.py` (`GET /api/plugins/{diagnostics,health,manifests}`, один include_router в main.py ДО plugin_router), UI-секция «Диагностика» в PluginsTab.tsx, тесты `tests/test_plugins_diagnostics.py`; PLUGIN_API_CONTRACT §10 / PLUGIN_SYSTEM.md обновлены |

### 3.4 AI Engine и агентная работа

| R-ID | Orig | Задача | P | Статус | Примечание |
|---|---|---|---|---|---|
| R-018 | AI-01 | Структурированные действия через Capability Gateway (capability ID, schema-validated params, READ auto / WRITE-CRITICAL confirm) | P1 | DONE | Lane A AI-01 (ветка `vibe/lane-a-ai01-df2011`): Capability Gateway в `agent_engine.py` + REST `/api/agents/capabilities*` + `/api/providers/capabilities`, UI Agents/Providers/Models; тесты `tests/test_plugins_ai_gateway.py`; после PLUG-01 (R-016) |
| R-019 | AI-02 | Провайдеры и потоковый протокол: матрица провайдеров, SSE-пути, лимиты, fallback, TTFT-метрики | P2 | DONE | Lane2: `PROVIDER_PROTOCOL_META` + `AgentEngine.provider_protocols()/fallback_chain()` (kind/protocol/SSE/auth/limits/timeout, redaction base_url, ключи только флагом), `_record_run` → история запусков + core/obs (TTFT), read-only `GET /api/providers/protocols`, UI-панели ProvidersTab/ModelsTab, тесты `tests/test_ai02_protocols.py` |
| R-020 | AI-03 | Council, judge и pipeline: критерии судьи, provenance, зависимости шагов | P2 | DONE | Lane2: расширение существующей council/pipeline-логики в `agent_engine.py` — `JUDGE_CRITERIA`, событие `judge_verdict` (winner_index/winner_name), provenance в meta (кто/модель/prompt_sha256, агенты, судья, шаги цепочки), `step_done` + provider/model, read-only `GET /api/agents/runs`, UI-панель AgentsTab, тесты `tests/test_ai03_council.py`; далее — AGENT-01 (R-057) |
| R-021 | AI-04 | Контекст проекта и память агентов: ROADMAP+HANDOFF как bootstrap-контекст, read-only доступ | P2 | DONE | Lane A AI-04 (ветка `vibe/lane-a-ai04-df2011`): bootstrap-контекст ROADMAP+HANDOFF в `agent_engine.py` (allowlist `BOOTSTRAP_DOCS`, read-only, лениво), REST `/api/agents/bootstrap-context`, UI AgentsTab; тесты `tests/test_plugins_ai04_bootstrap.py`; после AI-01 |

### 3.5 Frontend, UX и наблюдаемость

| R-ID | Orig | Задача | P | Статус | Примечание |
|---|---|---|---|---|---|
| R-022 | UI-01 | Типизация и декомпозиция: большие Tab-файлы (~59/35/30/28 KB), typed API contracts, хуки | P2 | DONE | Lane2 UX: typed контракты Update Manager в `src/types/index.ts` (`UpdateOverview`/`UpdateJournal`/`UpdateProgress`/…, `RepoStatus.detached`); декомпозиция UpdateWizardTab.tsx 35.6→4.7 КБ → `src/components/updates/` (хук `useUpdateWizard` + Header/JournalPanel/ActionSections/Report/HistorySection); RepositoriesTab.tsx — source-контракт тестов (`tests/test_repos_ui*.py`), вынесены только pure-хелперы (`src/components/repos/notice.ts`, `syncPresentation.ts`) |
| R-023 | UI-02 | Единый язык доступности: статусы, русские подписи, keyboard/focus, responsive, confirmation dialogs | P2 | DONE | Lane2 UX: новые общие компоненты `src/components/ui/` — `ConfirmDialog` (role=alertdialog, Escape, возврат фокуса), `NoticeBanner` (role=status/alert + кнопка закрытия), `ProgressBar` (role=progressbar), `StatusChip` (статус-тон); точечные правки в своих табах: aria-pressed у tablist, focus-visible ring, aria-live/role=alert |
| R-024 | OBS-01 | Структурированные события и метрики: correlation IDs, retention, redaction, RAM/VRAM, unsupported ≠ 0 | P2 | DONE | Lane2: новый модуль `core/obs.py` (ring buffer, retention max events/age, correlation IDs + X-Correlation-ID, redaction через `api.shared.redact_text` SEC-02, метрики RAM/VRAM с «unsupported ≠ 0» = null), read-only `GET /api/obs/events` + `/api/obs/metrics` в `api/routes_system.py`, `docs/OBSERVABILITY.md`, тесты `tests/test_obs.py` |
| R-025 | OBS-02 | Постоянные отчёты/история операций (по mistral) | P2 | DONE | PR #72, v3.19.7, в main |

### 3.6 CI, тестирование, эксплуатация, документация

| R-ID | Orig | Задача | P | Статус | Примечание |
|---|---|---|---|---|---|
| R-026 | CI-00 | Восстановить зелёный baseline: .gitattributes `docs/CHANGELOG.md text eol=crlf` (LF в объекте, CRLF в checkout) | P1 | DONE | Lane A CI-00 (ветка `vibe/lane-a-ci00-df2011`): fix d3b51df + guard-тесты baseline в `tests/test_docs_hygiene.py`; run 46043319757 (358 passed Windows / 357+1 failed Ubuntu, test_changelog_is_crlf) → green на main |
| R-027 | CI-01 | Реальные frontend-тесты в CI (typecheck/build) | P1 | DONE | v3.19.6, в main через PR #75 |
| R-028 | CI-02 | Интеграционные и e2e-сценарии | P1 | DONE | lane2 CI/OPS (ветка `vibe/lane2-ci-ops-df2011`, draft PR): `tests/test_e2e_api.py` — FastAPI-приложение в fixtures без nicegui-импортов (main.py не импортируется), TestClient/httpx; сценарии: `GET /api/updates/overview` read-only, mutating без Origin → 403 `origin_required`, `GET /api/agents/capabilities`, `GET /api/security/audit`; новый job `Integration (pytest)` в `.github/workflows/ci.yml` на ubuntu+windows со slim-deps (fastapi/httpx/pytest/ollama, без nicegui) |
| R-029 | CI-03 | Адаптивный выбор тестов/полный gate | P1 | DONE | lane2 CI/OPS (ветка `vibe/lane2-ci-ops-df2011`, draft PR): job `change-scope` в `ci.yml` — path-filter (PR только с `docs/**/*.md` → docs-gate `tests/test_docs_hygiene.py`+`tests/test_docs_api.py`, полный `pytest tests` иначе); полный suite также в nightly (schedule cron) и по label `full-ci` на PR; политика описана в PR body; guard-тесты `tests/test_ci_gate.py`; required для merge = зелёный CI |
| R-030 | OPS-01 | Windows, MEGA и запуск: smoke на реальной приёмке | P1 | DONE | lane2 CI/OPS (ветка `vibe/lane2-ci-ops-df2011`, draft PR): `scripts/smoke_windows.ps1` (ASCII-only, без BOM, пути с `$` в одинарных кавычках, git только через `& git $args`, dry-режим по умолчанию, `-Apply` для обновления в IDLE) + чек-лист `docs/OPERATIONS.md` (установка в `G:\Mega\git\drmAIcu`, launcher, апдейт в IDLE, обновление, restart); CI job `ops-smoke-parse` только парсит скрипт (`Parser::ParseFile` + ASCII/no-BOM), без запуска |
| R-031 | DEP-01 | Зависимости и поставка | P2 | DONE | Lane2: аудит — все записи requirements.txt импортируются в runtime; мёртвые пакеты удалены из package.json (dnd-kit/supabase/canvas-confetti/date-fns/framer-motion/lucide-react/react-router-dom/recharts + @types/canvas-confetti), `package-lock.json` пересобран (`npm ci` воспроизводим), `requirements-dev.txt` (pytest), инструкции в README; поле version не тронуто (релизный bump у владельца); тесты `tests/test_deps_audit.py` |
| R-032 | DOC-01 | Гигиена документации и преемственность | P2 | DONE | Lane2: `docs/HANDOFF.md` актуализирован под v3.19.13 + lane2; `tests/test_docs_hygiene.py` расширен (все docs/*.md в hard-wrap guard, метаданные H1/окончание файла, структура ROADMAP_CONSOLIDATED §3.3–3.6/§13 + DONE lane2, OBSERVABILITY.md, PLUG-02 эндпоинты в контракте); новый `docs/OBSERVABILITY.md`; без паддинга больших файлов |

### 3.12 Updater — auto-clean orphan journal tmp (lane11, UPD-07)

| R-ID | Orig | Задача | P | Статус | Примечание |
|---|---|---|---|---|---|
| R-162 | UPD-07 | orphan `journal.json.tmp` при терминальном state (`IDLE`/`COMPLETED`/`FAILED`; если `journal.json` отсутствует — state из самого tmp, иначе `IDLE`) auto-удаляется в `_load_journal` с записью события `orphan_tmp_removed` в journal + counter `updater.orphan_tmp_removed` в core.obs; при mid-operation state блокировка 423 `journal_temp_orphan` сохраняется (recovery flow) | P2 | DONE | lane11 (issue #126, ветка `vibe/lane11-upd07-orphan-tmp-df2011`, draft PR): `core/updater/manager.py` (`_load_journal(auto_clean_orphan_tmp=True)`, `_read_journal`, `_orphan_tmp_state`, `_remove_orphan_tmp`; read-only diagnostics/overview — `auto_clean_orphan_tmp=False`), тесты `tests/test_updater_orphan_tmp.py`; backup refs/stash и механика apply/recover НЕ менялись; §13 LANE11-UPD07 |

## 4. Phase B — Voice + Skills + MCP Foundation — R-033..R-045 (PROPOSED, без дат)

Источник: `ROADMAP_z.md` §13. Все задачи запускаются только после закрытия Phase A. Метрики — см. §10.

### 4.1 Голос (VOICE)

#### R-033 · VOICE-01 — Hybrid ASR stack — P1, DONE (lane3 VOICE, issue #102)
- **Реализация (lane3):** `core/voice/asr.py` — faster-whisper tiers small/medium/large, VRAM-aware pick_tier, LRU-eviction при VRAM ≥ 85%, hybrid retry на large-v3 при низкой confidence; `wer()`; метрики OBS `voice.asr.*`; `api/routes_voice.py` POST /api/voice/transcribe; тесты `tests/test_voice_asr.py`.
- **Суть:** faster-whisper medium для потоковой транскрипции (low latency, low VRAM) + large-v3 для финальной транскрипции сложных запросов + cloud fallback (Groq Whisper) при overload (ADR-14).
- **Поля:** зависимости: AI-02 (R-019), LOC-05-реестр моделей; метрики: ASR WER ≤ 12% на RU-наборе (цель Phase E — ≤ 6%), streaming p50 ≤ 400 ms; приёмка: реальные записи Windows, без видимых метрик, ASR backend eviction (LRU при VRAM ≥ 85%), custom vocabulary injection, явное согласие на cloud fallback.

#### R-034 · VOICE-02 — Wake word + VAD — P2, DONE (lane3 VOICE, issue #102)
- **Реализация (lane3):** `core/voice/vad.py` — energy-VAD (stdlib, PCM16), push-to-talk, wake word openWakeWord lazy и ВЫКЛ по умолчанию; false-trigger counter `voice.vad.false_triggers`; тесты `tests/test_voice_vad.py`.
- **Суть:** VAD + push-to-talk + опциональный wake word (openWakeWord); локально, без облака.
- **Поля:** зависимости: R-033; метрики: false-trigger rate, потребление CPU в idle; приёмка: включение/выключение в UI, индикация состояния в UI.

#### R-035 · VOICE-03 — TTS local (Piper/Kokoro) — P1, DONE (lane3 VOICE, issue #102)
- **Реализация (lane3):** `core/voice/tts.py` — Piper (lazy) + Kokoro fallback, выбор голоса из каталога `data/voice/models.json`, clamp скорости, строго offline, journal «что сказано», p95 gauge `voice.tts.p95_ms`; POST /api/voice/synthesize; тесты `tests/test_voice_tts.py`.
- **Суть:** локальный синтез речи, выбор голоса, регулировка скорости, офлайн-режим.
- **Поля:** зависимости: R-033; метрики: TTS p95 ≤ 800 ms; приёмка: playback без сети, журнал «что ушло в облако» пустой.

#### R-036 · VOICE-04 — Voice activity loop integration — P1, DONE (lane3 VOICE, issue #102)
- **Реализация (lane3):** `core/voice/loop.py` — речь → ASR → intent → structured action через Capability Gateway R-018 (`engine.execute_capability`, WRITE/CRITICAL → confirmation_required, явное подтверждение) → TTS-ответ; barge-in; e2e p50 gauge `voice.e2e_ms.p50`; journal; POST /api/voice/turn; UI VoiceTab; тесты `tests/test_voice_loop.py` + `tests/test_voice_api.py`.
- **Суть:** цикл речь → ASR → intent → структурированное действие через Capability Gateway (R-018) → подтверждение WRITE/CRITICAL голосом/на экране → исполнение → TTS-отчёт; полная корреляция в журнале.
- **Поля:** зависимости: R-018, R-033..R-035; метрики: voice e2e p50 ≤ 1500 ms (Phase B); приёмка: barge-in, явное подтверждение опасных действий, журнал.

#### R-037 · VOICE-05 — Cloud ASR fallback при overload — P2, DONE (lane3 VOICE, issue #102)
- **Реализация (lane3):** opt-in ТОЛЬКО через явное согласие (POST /api/voice/cloud-consent → data/voice/consent.json, по умолчанию ВЫКЛ); SSRF-gate `validate_url` + запрет loopback/private, ключ — env/OS credential store (не в логах), redaction + journal + counter `voice.asr.cloud`; см. `core/voice/asr.py::_cloud_fallback`.
- **Суть:** при исчерпании локальных ресурсов — cloud ASR с явным согласием пользователя и записью в журнал.
- **Поля:** зависимости: R-033; метрики: доля cloud-fallback запросов; приёмка: opt-in, redaction, запись «что ушло в облако».

### 4.2 Навыки (SKILL)

#### R-038 · SKILL-01 — Markdown-first skill format spec — P1, DONE (lane3 SKILL, issue #100)
- **Суть:** формат навыка = `.md` манифест (инструкции + `tool.schema.json`) в `data/skills/<name>/`; Python-плагины v1.2 остаются для low-level tools (ADR-11). Навыки вызывают capabilities только через Gateway.
- **Поля:** зависимости: R-016/R-018; приёмка: schema validation при load, skills без подтверждённых прав не выполняют ни одного WRITE.
- **DONE (lane3, issue #100):** формат v1.0 зафиксирован в `docs/SKILLS.md` + `core/skills/`: `data/skills/<name>/skill.md` (строгий frontmatter: name/version/description/author/capabilities) + `tool.schema.json`; schema validation при load (`core/skills/schema.py`); Python-плагины не смешиваются (ADR-11); seed `data/skills/repo-status/`; тесты `tests/test_skills_format.py`.

#### R-039 · SKILL-02 — Skill loader & cache — P1, DONE (lane3 SKILL, issue #100)
- **Суть:** загрузка, кэш, hot-reload навыков; вызов capabilities через существующий механизм, без прямого кода.
- **Поля:** зависимости: R-038; метрики: skill_execution_latency_p50 ≤ 200 ms; приёмка: unknown capability/malformed params/replay/expired confirmation отклоняются — тесты наследуют приёмку AI-01.
- **DONE (lane3, issue #100):** `core/skills/manager.py::SkillManager` — load + cache + hot-reload по сигнатурам (mtime_ns,size); capabilities `<skill>.<cap>` только через gateway (`GET /api/skills/capabilities`, `POST /api/skills/exec` → `PluginManager.exec`, без прямых side-effects); unknown/malformed/replay → структурные ошибки (`unknown_capability`/`invalid_params`/`confirmation_invalid`); метрика skill_execution_latency_p50 ≤ 200 ms (`GET /api/skills/metrics` + core/obs); тесты `tests/test_skills_loader.py`, `tests/test_skills_api.py`.

#### R-040 · SKILL-03 — Skill editor UI — P2, DONE (lane3 SKILL, issue #100)
- **Суть:** UI-редактор .md-навыков с превью capabilities и валидацией schema.
- **Поля:** зависимости: R-038, R-039; приёмка: превью diff, валидация, откат.
- **DONE (lane3, issue #100):** таб «Навыки» (`src/components/tabs/SkillsTab.tsx` + `useSkills.ts` + `services/skills.ts`, TabId `'skills'`, кнопка в Header, рендер в App.tsx) поверх `api/routes_skills.py`: превью capabilities (id→target, permission/policy, schema), редактор skill.md + tool.schema.json, dry-run валидация, preview diff, rev-бэкапы и откат в `data/skills/.backups/`; тесты `tests/test_skills_api.py`, `tests/test_skills_ui.py`.

#### R-041 · SKILL-04 — Skill marketplace local index — P2, DONE (lane3 SKILL, issue #100)
- **Суть:** локальный индекс пакетов навыков (без публикации вне v1.0, ADR-07); позже — signing/verification (MKT-01, R-062).
- **Поля:** зависимости: R-038; приёмка: импорт пакета = diff rev/validate + подпись/хеш в манифесте; injection-сценарии закрыты.
- **DONE (lane3, issue #100):** локальный индекс `data/skills/index.json` (STORAGE_CONTRACT envelope, fail closed на unknown schema); импорт = staging + diff rev/validate + sha256 обоих файлов в index (`POST /api/skills/import`); injection отключён (только skill.md + tool.schema.json, no links, код не исполняется); публикации v1.0 нет (ADR-07); тесты `tests/test_skills_index.py`.

### 4.3 MCP

#### R-042 · MCP-01 — MCP client adapter (внешние MCP-servers → Capability Gateway) — P1, DONE
- **Суть:** подключение внешних MCP-servers (filesystem, playwright, git и др.) как capabilities с обязательной классификацией READ/WRITE/CRITICAL (ADR-10).
- **Поля:** зависимости: R-018; метрики: mcp_tool_call_latency_p50 ≤ 150 ms; приёмка: контракт-документ + матрица рисков, без кода.

#### R-043 · MCP-02 — MCP server export (Capability Gateway → MCP-server для IDE) — P2, DONE
- **Суть:** drmAIcu сам становится MCP-server для внешних IDE (Cursor, Claude Desktop, Cline); только READ на первом этапе, мутации — отдельное решение владельца.
- **Поля:** зависимости: R-042; приёмка: внешний клиент видит диагностику, состояние обновлений, repos READ.

#### R-044 · MCP-03 — MCP transport (stdio + SSE + HTTP) — P2, DONE
- **Суть:** управление соединениями MCP (launch/stop/health), изоляция секретов, redaction в логах (наследует OBS-01, R-024).
- **Поля:** зависимости: R-042; приёмка: malformed-ответы не роняют ядро.

#### R-045 · MCP-04 — MCP auth & permission bridging — P1, DONE
- **Суть:** мост auth/permissions между MCP-миром и Gateway: единый формат истории, при смеже модели — пересборка промпта, сжатие и суммаризация; контекст хранится единообразно.
- **Поля:** зависимости: R-042, R-014; риски: auth bridging, sync permissions, malicious MCP-server; mitigation: SANDBOX-01/02 (R-060/R-061), default CRITICAL для всех MCP tools.

## 5. Phase C — Computer Use + Vibe Coding Router — R-046..R-056 (PROPOSED, без дат)

Источник: `ROADMAP_z.md` §14.

### 5.1 Экран и Computer Use (SCREEN)

#### R-046 · SCREEN-01 — Screenshot capture + Qwen2-VL local vision — P1, DONE
- **Суть:** захват экрана + локальная vision-модель (Qwen2-VL или LLaVA-NeXT) для структурированного описания экрана; кэш скриншотов (ADR-13).
- **Поля:** зависимости: LOC-05 (R-071); метрики: vram_budget_utilization < 85% sustained; приёмка: координаты элементов валидируются на реальной машине.
- **Реализация (lane4, issue #106, ветка `vibe/lane4-screen-cap-phase-c-df2011`, draft PR):** `core/screen/capture.py` (цепочка mss→pillow→pyautogui, stdlib-PNG энкодер, кэш `data/screen/shots/` MAX 20) + `core/screen/vision.py` (`describe() -> {text, elements[bbox 0..1], model, vram_mb}`; VLM tiers small/large через локальный Ollama, VRAM-aware pick_tier + eviction/unload `keep_alive=0` при usage ≥ 0.85, gauge `screen.vram.utilization`), REST `api/routes_screen.py` (`POST /api/screen/capture|describe`, read-only status/models/metrics/journal/shots/shot), UI ScreenTab + `TabId 'screen'` + кнопка в Header, `data/screen/{README.md,models.json}` (бинарники в .gitignore), `docs/SCREEN.md`, тесты `tests/test_screen_*.py`; облако — нет.

#### R-047 · SCREEN-02 — OCR (Tesseract + PaddleOCR fallback) — P2, DONE
- **Суть:** распознавание текста с экрана для визуально «тяжёлых» UI; fallback-цепочка OCR.
- **Поля:** зависимости: R-046; приёмка: точность на RU/EN текстах, журнал.
- **Реализация (lane4, issue #106, ветка `vibe/lane4-screen-cap-phase-c-df2011`, draft PR):** `core/screen/ocr.py` (`ocr() -> {text, engine, boxes}`; цепочка tesseract CLI `-l rus+eng` TSV→боксы → PaddleOCR lazy; `cer()` для приёмки RU/EN; counters `screen.ocr.runs`), REST `POST /api/screen/ocr`, UI ScreenTab (текст + боксы), каталог `data/screen/models.json → ocr.engines`, `docs/SCREEN.md`, тесты `tests/test_screen_ocr.py` + `tests/test_screen_api.py` (моки runner/paddle_factory, без бинарников).

#### R-048 · SCREEN-03 — OS automation layer (pyautogui + pyperclip + win32api/xdotool) — P1, DONE (lane4 SCREEN-AUTO, issue #107)
- **Суть:** гибрид UIA-first + vision-fallback: клики/ввод текста/горячие клавиши под управлением локального LLM; каждое действие = WRITE-подтверждение (capability через Gateway, R-018).
- **Поля:** зависимости: R-046, R-018; приёмка: batch-цепочки не выполняются без подтверждения, автономный режим нет.
- **Реализация (lane4):** `core/screen/automation.py` — UIA-first (comtypes, Windows) → vision-fallback (capture+vision, контракт SCREEN-CAP issue #106) → raw coordinates (pyautogui/pyperclip, lazy); каждое действие — capability `screen.*` через Capability Gateway R-018 (WRITE→confirm, `screen.delete` CRITICAL→token), batch = WRITE (fail-fast, abort-flag), autonomous отклоняется; `api/routes_screen_auto.py` (+1 строка в `api/__init__.py` ALL_ROUTERS), AutoTab + TabId `auto` + кнопка в Header; метрики `screen.action.*` в OBS, журнал `data/screen/automation.jsonl` (redaction, без содержимого ввода); тесты `tests/test_screen_auto_*.py`.

#### R-049 · SCREEN-04 — CRITICAL-step visual validation gate — P1, DONE (lane4 SCREEN-AUTO, issue #107)
- **Суть:** VLM pre-check перед CRITICAL-шагами (удаление, необратимые операции, системные изменения): модель видит экран, валидирует цель, только потом — отдельное подтверждение владельца (ADR-13).
- **Поля:** зависимости: R-046, R-048; метрики: computer_use_success_rate ≥ 60% (Phase C); приёмка: wrong-element блокируется, журнал попыток.
- **Реализация (lane4):** `core/screen/gate.py` — VLM pre-check перед CRITICAL (capture→vision, fail-closed при недоступном vision), match по name/role/bbox, wrong-element → blocked; gauge `screen.computer_use_success_rate` + counters `screen.gate.check:*` в OBS; POST /api/screen-auto/gate/check; CRITICAL-действия в automation проходят gate до выполнения; `docs/SCREEN_AUTOMATION.md`; тесты `tests/test_screen_auto_gate.py`.

### 5.2 Роутер моделей (LLM-ROUTER)

#### R-050 · LLM-ROUTER-01 — Capability matrix (tasks × models × quotas × VRAM × success-rate) — P1, DONE (lane4 ROUTER Phase C, issue #108)
- **Суть:** матрица «задача → модель» с автообновлением по метрикам; lookup ≤ 5 ms (ADR-12).
- **Поля:** зависимости: R-019, R-024; метрики: local_model_utilization_rate ≥ 80%; приёмка: fake-server тесты (обрывы, медленный стрим, таймаут).

#### R-051 · LLM-ROUTER-02 — Cloud quota tracker per provider — P1, DONE (lane4 ROUTER Phase C, issue #108)
- **Суть:** трекинг дневных/недельных лимитов free-tier провайдеров (Groq 30k tok/h + 14.4k req/day, OpenRouter, Together, HF, Gemini free) с auto-refresh из rate-limit headers (ADR-16); Quota Ledger (SQLite) по claude.
- **Поля:** зависимости: R-050; метрики: cloud_quota_burn_rate < 30k tok/h (Groq free); приёмка: hard-stop по daily cost cap, никакого silent fallback на paid.

#### R-052 · LLM-ROUTER-03 — Failover chain (local → cloud free → cloud paid) — P1, DONE (lane4 FAILOVER, issue #109)
- **Суть:** автоматическая цепочка fallback при исчерпании локальных ресурсов; cloud paid — только opt-in.
- **Поля:** зависимости: R-050, R-051; приёмка: видимый журнал переключений, circuit breaker (cooldown 60 s, max_hops 3 — вариант claude, см. §12).

#### R-053 · LLM-ROUTER-04 — Switching trigger: cloud quota 429 ONLY — P1, DONE (lane4 FAILOVER, issue #109)
- **Суть:** переключение внутри local НЕ автоматическое; единственный триггер ухода в cloud — quota 429 (решение владельца 28.11.2026, ADR-12). Спорный узел: claude предлагает расширенный список fallback (см. §12).
- **Поля:** зависимости: R-051; приёмка: router explain показывает, куда пойдёт запрос и почему.

### 5.3 Vibe-кодинг (VIBE)

#### R-054 · VIBE-01 — Vibe-coding loop (voice → skill match → code gen → PATCHMASTER apply) — P1, DONE (lane4 VIBE, issue #110)
- **Суть:** полный цикл «сказал → понял → сгенерировал патч → проверил (tsc/pytest по затронутой области) → согласовал → применил в PATCHMASTER»; смена модели/провайдера на любом шаге прозрачна и логируется.
- **Поля:** зависимости: R-036, R-038, R-009/R-010; метрики: vibe_first_iteration_success ≥ 40% (Phase C, цель E — ≥ 75%); приёмка: превью diff обязателен, apply — только после подтверждения.

#### R-055 · VIBE-02 — Multi-model orchestration for long tasks — P2, DONE (lane4 VIBE, issue #110)
- **Суть:** для длинных задач — оркестрация нескольких моделей (генерация → self-check → judge, не дублируя AI-03/R-020).
- **Поля:** зависимости: R-020, R-050, R-051; приёмка: маршрутизация моделей внутри одной задачи видна в UI и журнале.

#### R-056 · VIBE-03 — Self-healing on test failure — P2, DONE (lane4 VIBE, issue #110)
- **Суть:** авто-retry при падении тестов с другой моделью/промптом; escalation на [tool_call_invalid_x2, self_check_failed, user_thumbs_down] (вариант claude).
- **Поля:** зависимости: R-054, R-055; приёмка: не более N подряд ретраев без участия пользователя.

## 6. Phase D — Multi-Agent + OS Sandbox — R-057..R-061 (PROPOSED, без дат)

Источник: `ROADMAP_z.md` §15.

#### R-057 · AGENT-01 — Multi-agent council for complex tasks — P2, DONE (lane6 COUNCIL, issue #117)
- **Суть:** расширение legacy AI-03 (R-020): несколько агентов разбирают сложную задачу, спорят, голосуют; provenance ответа обязателен.
- **Поля:** зависимости: R-020, R-018; приёмка: журнал council (кто что предложил, какой вердикт), deterministic fixtures.
- **Реализация (lane6 COUNCIL, issue #117):** `core/agents/council.py` — `run_council(task, agents, judge_model=None) -> {verdict, votes, provenance}` + `stream_council` (SSE); council-раунды (ответы + голосование) на small локальной модели через `core/router` lookup (read-only, ADR-12), финальный вердикт judge — на large; `core/agents/provenance.py` (prompt/verdict sha256, agent-ref, votes); REST `POST /api/agents/council` (SSE) в `api/routes_agents.py`, UI-панель в `AgentsTab.tsx`, `docs/AGENTS_COUNCIL.md`, `tests/test_agents_*.py` (моки LLM); журнал council-раундов — в Event Bus (`data/agents/events.jsonl`, `council.*`).

#### R-058 · AGENT-02 — Long-running agent loops with checkpoint/resume — P2, DONE (lane7 LOOPS, issue #118)
- **Суть:** долгие циклы агента с checkpoint/resume: после падения процесс продолжается с последней контрольной точки, а не с начала.
- **Поля:** зависимости: R-057, R-012 (STORE-01); приёмка: kill -9 на середине → resume восстанавливает состояние.
- **Реализация (lane7, issue #118, draft PR `vibe/lane7-loops-phase-d-df2011`):** `core/vibe/checkpoint.py` (`save_checkpoint(run_id, step, state)` / `load_checkpoint(run_id) -> dict | None` / `list_checkpoints()`) + per-run checkpoint-файлы `data/vibe/checkpoints/<run_id>.json` (в .gitignore; envelope STORAGE_CONTRACT §8.1, atomic write fsync, fail closed на unknown schema_version, no downgrade); `core/vibe/loop.py` — checkpoint после каждого шага, `resume()` из последнего checkpoint (восстановление run даже при потере state.json); `api/routes_vibe.py` — `POST /api/vibe/runs/{id}/resume` (+ опц. `confirmation_token` для CRITICAL), read-only `GET /api/vibe/checkpoints`, checkpoint в run detail; VibeTab — статус run + Resume; `tests/test_vibe_checkpoint.py` (kill -9 → resume, atomic write, fail closed).

#### R-059 · AGENT-03 — Inter-agent messaging via Event System — P3, DONE (lane6 COUNCIL, issue #117)
- **Суть:** обмен сообщениями между агентами через Event Bus (plan.created, step.started, tool.call, tool.result, file.diff, screen.snapshot, router.switch, quota.warning, confirm.request, error, done — вариант claude).
- **Поля:** зависимости: R-057, R-024; приёмка: live trace виден в UI/JSONL.
- **Реализация (lane6 COUNCIL, issue #117):** `core/agents/events.py` — `EventBus` с allowlist событий (+ `council.*`), `emit(event, payload)`, подписки (exact / `prefix.*` / `*`), ring buffer с retention, append-only JSONL `data/agents/events.jsonl` (redaction SEC-02, cap 5 МБ, symlink→skip), эмит в `core/obs` (read-only, kind `agent.event`, correlation IDs); REST read-only `GET /api/agents/events` + SSE `GET /api/agents/events/stream` в `api/routes_agents.py`, UI-панель trace в `AgentsTab.tsx`, `data/agents/README.md` + .gitignore runtime, `docs/AGENTS_COUNCIL.md`, `tests/test_agents_*.py`.

#### R-060 · SANDBOX-01 — Windows AppContainer / restricted token для Python-плагинов — P1, DONE (lane5 SANDBOX, issue #116)
- **Суть:** OS-sandbox для сторонних Python-плагинов и MCP-servers: AppContainer/restricted token на Windows, отдельный реестр рисков.
- **Поля:** зависимости: R-016; метрики: sandbox_violations_blocked; приёмка: плагин без прав не видит сеть/файлы вне allowlist.

#### R-061 · SANDBOX-02 — Linux namespaces + seccomp — P2, DONE (lane5 SANDBOX, issue #116)
- **Суть:** то же для Linux: namespaces + seccomp; единое решение вендора после Windows.
- **Поля:** зависимости: R-060; приёмка: identичный контракт проверок на двух ОС.

## 7. Phase E — Marketplace + Autonomous Loop — R-062..R-065 (R-062/R-063 DONE — lane8 MKT issue #119; R-064 DONE — lane9 AUTO issue #124; R-065 DEFERRED per ADR-08; без дат релиза)

Источник: `ROADMAP_z.md` §16.

#### R-062 · MKT-01 — Local skill marketplace with signing/verification — P2, DONE (lane8 MKT, issue #119)
- **Суть:** локальный маркетплейс навыков с подписью/верификацией пакетов (signing + hash в манифесте); вне v1.0 — без публикации (ADR-07).
- **Поля:** зависимости: R-041, R-060; приёмка: неподписанный пакет не устанавливается; rev/validate обязателен.
- **DONE (lane8 MKT, issue #119, ветка `vibe/lane8-mkt-phase-e-df2011`, draft PR):** `core/skills/marketplace.py` (`sign_package`/`verify_package_manifest`/`install_package`/`revoke` — HMAC-SHA256 + content hash в `manifest.json` пакета, dir/.zip; fail closed: `missing_manifest`/`hash_mismatch`/`signature_invalid`/`unknown_key`/`injection_rejected`; sandbox-контракт `core.sandbox.verify_package` lazy-import, недоступен → `sandbox_unavailable`), `api/routes_skills_marketplace.py` (`/api/skills/marketplace/*`: list/revoked/audit/chain read-only + sign/verify/install/revoke POST под origin-guard; роутер в `ALL_ROUTERS` перед `skills_router`, guard lane3 ADR-07 не тронут), `SkillManager.install_marketplace_package` (проверка подписи до распаковки в data/skills), `data/skills/marketplace/` (index.json/revoked.json/audit.jsonl/keys — gitignored, в git только README), секция marketplace в SkillsTab, `docs/MARKETPLACE.md`, тесты `tests/test_skills_marketplace.py` (21). Без публикации v1.0 (ADR-07).

#### R-063 · MKT-02 — Skill provenance & supply-chain integrity — P3, DONE (lane8 MKT, issue #119)
- **Суть:** provenance-цепочка навыков: кто автор, откуда пакет, какие зависимости; аудит поставок.
- **Поля:** зависимости: R-062; приёмка: отзыв (revocation) пакета работает.
- **DONE (lane8 MKT, issue #119, ветка `vibe/lane8-mkt-phase-e-df2011`, draft PR):** `core/skills/provenance.py` — append-only `data/skills/marketplace/audit.jsonl` (кто signer/key_id/author, откуда локальный source, как проверено: alg + hash + sha256 файлов + sandbox; события sign/verify/install/install_rejected/revoke) + `chain(package_id)`; revocation: `revoked.json` (envelope), revoked-пакет не ставится (fail closed) и удаляется из `index.json` + установленный навык удаляется из `data/skills/<name>/` (rev-бэкап); запись `provenance` (who/from/how) в индексе маркетплейса; `docs/MARKETPLACE.md` §4; тесты revocation/provenance в `tests/test_skills_marketplace.py`.

#### R-064 · AUTO-01 — Autonomous long-running dev loop — P2, DONE (lane9 AUTO, issue #124)
- **Суть:** автономный долгий цикл разработки: задача → план → шаги → self-check → продолжение; CRITICAL-шаги — только через confirmation UI (single-use token TTL 15 мин).
- **Поля:** зависимости: R-054..R-056, R-057..R-059; метрики: auto_loop_tasks_per_hour; приёмка: kill-switch, журнал, лимит задач/час.
- **DONE (lane9 AUTO, issue #124, ветка `vibe/lane9-auto-phase-e-df2011`, draft PR):** `core/vibe/auto.py` (`AutoLoop`: задача → план (LLM-планировщик, deterministic fallback) → шаги = `VibeLoop.run` (generate → preview → self-check → [apply]) → council R-057 на спорных шагах → checkpoint R-058 после каждого шага → продолжение; kill-switch `stop`/`kill_all` → `killed` между шагами + journal `vibe.auto.*`; лимиты `max_tasks`/`max_hours`/`max_tasks_per_hour` → `limit_reached`; метрика `auto_loop_tasks_per_hour` (gauge core/obs + metrics); CRITICAL-шаг только со single-use token TTL 15 мин (семантика Capability Gateway R-018) — без валидного токена не выполняется: цикл в `awaiting_confirmation`, resume с token применяет и продолжает; kill -9 → resume читает последний checkpoint с диска и продолжает с последней контрольной точки), REST в `api/routes_vibe.py` (`GET /api/vibe/auto{,/cycles,/cycles/{id},/journal,/metrics}` + POST `/api/vibe/auto/start`, `/api/vibe/auto/kill`, `/api/vibe/auto/{cycle_id}/stop`, `/api/vibe/auto/{cycle_id}/resume` — mutating под origin-guard SEC-01), UI секция «AUTO (R-064)» в `src/components/tabs/VibeTab.tsx` + типы в `src/types/index.ts`, `data/vibe/auto/` (state/journal/confirmations/checkpoints — .gitignore, в git только README), `docs/VIBE.md` §10, `tests/test_vibe_auto.py` (15: моки LLM, kill-switch, лимиты, CRITICAL token, kill -9 → resume, council, e2e REST); §13 LANE9-AUTO; CHANGELOG append (CRLF); version НЕ повышена (релиз v3.19.20 — владелец релиза после merge lane9–lane13).

#### R-065 · AUTO-02 — Edge deployment & remote agent mode — DEFERRED per ADR-08
- **Суть:** удалённый режим агента / edge-деплой — отложено: сначала доказать ценность и безопасность локального автономного режима (ADR-08: никаких больших rewrite, миграций БД, удалённого доступа).
- **Поля:** статус: DEFERRED; revisit после Phase E review.

## 8. Долгосрочная карта версий (фазы 0–5 из legacy ROADMAP.md §12) — R-066..R-094 (PROPOSED, без дат)

Источник: `docs/ROADMAP.md` §12 (ред. 1.7+). Это альтернативная «вертикальная» декомпозиция Vision 4.x по версиям; она Дополняет фазы B–E из §4–§7 (горизонтальная), а не заменяет их. Матрица версий в конце.

### 8.1 Фаза 0 — аудит и фундамент (первый инкремент разделения)

| R-ID | Orig | Задача | P | Статус |
|---|---|---|---|---|
| R-066 | LOC-01 | Инвентаризация провайдерного слоя: фактическая матрица провайдеров (транспорт, health, streaming, модели, контекстные лимиты, таймауты, 429/401 → живой статус) | P1 | AUDIT |
| R-067 | SKILL-01 | Аудит Capability Gateway и Plugin-контрактов под скиллы: схема capability, классификация доступа, single-use токены, журнал | P1 | AUDIT |
| R-068 | MCP-01 | Исследование MCP: транспорт (stdio первым), модель угроз, как MCP tools → capabilities с обязательной классификацией READ/WRITE/CRITICAL | P2 | AUDIT |

### 8.2 Фаза 1 — локальное ядро local-first (ориентир v3.20.x–3.24.x)

| R-ID | Orig | Задача | P | Статус |
|---|---|---|---|---|
| R-069 | LOC-02 | Единый профиль локального провайдера (Ollama/LM Studio/BIONIC/STRATA): capabilities, контекстные лимиты, TTFT-метрики, health, деградации в UI; следует unification-план AI-02 | P1 | OPEN после R-066 |
| R-070 | LOC-03 | Политика «локально по умолчанию»: маршрутизация по умолчанию на локальную модель; облачный провайдер — только явный opt-in | P1 | OPEN после R-069 |
| R-071 | LOC-04 | VRAM/ресурсный менеджмент: профиль моделей, occupied VRAM, приоритеты между консолью/агентами/голосом/экром через ResourceGovernor; unsupported ≠ 0 (следует OBS-01) | P2 | OPEN после R-069 |
| R-072 | LOC-05 | Модельный реестр: размер, квант, последнее использование, назначение (chat/vision/STT/TTS/код); фундамент для фаз 3–4 | P2 | OPEN |
| R-073 | LOC-06 | Опциональный встроенный llama.cpp-провайдер (gguf-загрузка, горячая смена) — только если реестр R-072 покажет потребность; не дублировать Ollama | P3 | DEFERRED |

### 8.3 Фаза 2 — скиллы и MCP (ориентир v4.0–4.2)

| R-ID | Orig | Задача | P | Статус |
|---|---|---|---|---|
| R-074 | SKILL-02 | Контракт скилла: ID, версия, класс доступа READ/WRITE/CRITICAL, schema-validated параметры; регистрация в Gateway как capability; скилл = переиспользование существующего механизма, не второе исполнение | P1 | DONE (lane12 SKILL2, issue #127) |
| R-075 | SKILL-03 | Файловые скиллы: чтение/поиск/организация файлов в границах FILE-01; WRITE — только с подтверждением; удаление/системные области = CRITICAL | P1 | DONE (lane12 SKILL2, issue #127) |
| R-076 | SKILL-04 | Импорт скилл-пакетов: не доверенный код — diff rev/validate, разрешения по умолчению, подпись/хеш в манифесте; injection-сценарии закрыты | P2 | OPEN |
| R-077 | MCP-02 | MCP-клиент stdio: подключение внешнего MCP-сервера как источника tools; tool → capability с обязательной классификацией; вывод MCP — не доверенные данные | P1 | DONE (lane13, issue #128) |
| R-078 | MCP-03 | MCP over HTTP/SSE: управление соединениями (launch/stop/health), изоляция секретов, redaction в логах (следует OBS-01) | P2 | DONE (lane13, issue #128) |
| R-079 | MCP-04 | drmAIcu как MCP-сервер: экспорт capabilities (диагностика, состояние обновлений, repos READ) внешним MCP-клиентам; только READ на первом этапе | P3 | OPEN |

### 8.4 Фаза 3 — голосовой канал (ориентир v4.3–4.6)

| R-ID | Orig | Задача | P | Статус |
|---|---|---|---|---|
| R-080 | VOICE-01 | Выбор локального STT: русский язык, размер/квант модели, VRAM, задержка; кандидаты из реестра R-072 | P1 | AUDIT |
| R-081 | VOICE-02 | Микрофонный канал: VAD, push-to-talk, постоянная индикация записи, полное локальное распознавание; аудио не покидает машину | P1 | OPEN после R-080 |
| R-082 | VOICE-03 | Intent-слой: речь → структурированное намерение → вызов capability через Gateway; тот же путь, что и текстовый консольный запрос | P2 | OPEN после R-081 |
| R-083 | VOICE-04 | Локальный TTS-ответ: синтез речи локально, настройка голоса/скорости, отключаемый | P2 | OPEN |
| R-084 | VOICE-05 | Диалог и прерывания: контекст диалога, barge-in, wake word — только после стабильности R-081..R-083 | P3 | OPEN |

### 8.5 Фаза 4 — действия на экране и с файлами ПК (ориентир v4.6–4.9)

| R-ID | Orig | Задача | P | Статус |
|---|---|---|---|---|
| R-085 | SCR-01 | Аудит UIA/pywinauto на Windows: какие приложения доступны через UI automation, какие нет; матрица «приложение → доступно» на реальной машине | P1 | AUDIT |
| R-086 | SCR-02 | Vision-контур: скриншот → локальная vision-модель → структурированное описание экрана (элементы, текст, состояние); постоянная индексация экрана | P1 | OPEN после R-085, R-072 |
| R-087 | SCR-03 | Исполнитель действий: UIA-first, vision-fallback: клик/ввод текста/горячие клавиши; каждое действие = WRITE-подтверждение через AI-01; batch-цепочки не выполняются без подтверждений | P1 | OPEN после R-086 |
| R-088 | SCR-04 | Guardrails: whitelist приложений, запрос илю injection в окно с повышенными правами, горячая клавиша немедленной остановки цепочки, полный журнал действий со скриншотами (следует OBS-01) | P2 | OPEN параллельно R-087 |
| R-089 | SCR-05 | Наблюдательный READ-режим: экран → контекст для диалоговых запросов («что у меня открыто»), только READ, появляется в UI явно | P2 | OPEN после R-086 |

### 8.6 Фаза 5 — вайб-кодинг и роутинг лимитов (параллельно с фазами 2–4)

| R-ID | Orig | Задача | P | Статус |
|---|---|---|---|---|
| R-090 | VB-01 | Аудит лимитов и ошибок провайдеров: где видны 429/401/квоты, как ведутся, фактическая матрица по провайдерам | P1 | AUDIT |
| R-091 | VB-02 | Политика переключения: автоматическая цепочка fallback — локальная модель → облачный ключ → следующая облачная; каждая смена модели видна в UI и журнале | P1 | OPEN после R-090 |
| R-092 | VB-03 | Vibe-Loop: генерация патча → self-check (тесты по затронутой области) → судья → превью в PATCHMASTER → apply после подтверждения | P1 | OPEN после R-074, AI-02 |
| R-093 | VB-04 | Маршрутизация по типу задачи: «модель выбрана» и «код проверен тестами» — разные вещи; для code — отдельный контур (coder-модели из реестра) | P2 | OPEN после R-072 |
| R-094 | VB-05 | Наблюдаемость вайб-циклов: отдельные метрики (успех первой итерации, стоимость, задержки) поверх OBS-01 | P2 | OPEN после R-092 |

### 8.7 Матрица версий (ориентиры, не обещания)

| Версия | Содержание |
|---|---|
| 3.19.x | Phase A (операционный backlog, R-001..R-032); текущая линия |
| 3.20.x–3.24.x | Фаза 1: локальное ядро local-first (R-069..R-073) поверх аудита (R-066..R-068) |
| 4.0–4.2 | Фаза 2: скиллы + MCP (R-074..R-079) |
| 4.3–4.6 | Фаза 3: голосовой канал (R-080..R-084) |
| 4.6–4.9 | Фаза 4: действия на экране и файлах ПК (R-085..R-089) |
| 4.x параллельно | Фаза 5: вайб-кодинг и роутинг лимитов (R-090..R-094) |
| v4.x | umbrella Vision 4.x (фазы B–E из §4–§7) — долгосрочная цель |

**Что сознательно НЕ входит ни в одну фазу:** PATCHMASTER остаётся единственным путём AI-правок исходников; скиллы/MCP/голос не получают прямой доступ к записи исходников и не вызывают apply_patch в обход PATCHMASTER; READ — автоматически, WRITE — с подтверждением, CRITICAL — с отдельным явным подтверждением; автономного режима нет; force push/reset --hard/удаление recovery refs — запрещены; локальные данные (скриншоты, аудио, история) не покидают машину без явного opt-in; никаких фиктивных метрик качества без реальных измерений; «зелёный» статус без запуска тестов не засчитывается.

## 9. Альтернативные декомпозиции (другие архитекторы) — R-095..R-161 (PROPOSED, без дат)

Эти три источника предлагают иную нарезку того же Vision 4.x. Они сохранены как альтернативы: при планировании конкретной итерации выбирается одна декомпозиция (основная — §4–§8), остальные — референсы. Конфликты с большинством зафиксированы в §12.

### 9.1 Горизонты A–E (источник: ROADMAP_kimi.md) — R-095..R-116

Горизонт A — локальный фундамент (после AI-01, параллельно с P2-аудитами):

| R-ID | Orig | Задача | P | Статус |
|---|---|---|---|---|
| R-095 | LOCAL-01 | Local Model Manager: скачивание/кеш/удаление локальных моделей (GGUF через huggingface_hub, встроенный backend llama.cpp рядом с Ollama/LM Studio/Strata/Bionic), прогресс, проверка хэшей, очередь, отмена, автовыгрузка embed-моделей как в существующем UI | P2 | OPEN |
| R-096 | LOCAL-02 | Единый Inference Router: local-first маршрутизация по профилям задач (code/chat/vision/fast/judge), глобальный no-cloud переключатель, политика «облако только с явной пометкой приватности», единый envelope для синхронных и SSE-путей | P1 | OPEN |
| R-097 | LOCAL-03 | Реестр локальных моделей + бенчмарки: tok/s, TTFT, качество на детерминированных fixtures, рекомендации по квантованию и контексту с учётом VRAM, честные метрики «подходит/не подходит» | P2 | OPEN |
| R-098 | LOCAL-04 | GPU/VRAM telemetry + offload-advisor: подбор n_gpu_layers, контекста и bata под свободную VRAM; источник — существующий мониторинг RAM/VRAM; unsupported ≠ 0 (следует OBS-01) | P2 | OPEN |
| R-099 | LOCAL-05 | Приватный режим: глобальный запрос «не уходить наружу», redaction секретов перед любым внешним вызовом (следует SEC-01), журнал «что ушло в облако» с временем, провайдером и промптом | P1 | OPEN |
| R-100 | LIM-01 | Quota Tracker: учёт daily/weekly лимитов облачных провайдеров, значения задаёт владелец вручную + автовосстановление по HTTP 429 и заголовкам ответа; диск остатков в UI; никакого hardcode квот, free-tier условия меняются | P2 | OPEN |
| R-101 | LIM-02 | Circuit breaker и fallback-цепочки: порядок local → cloud-A → cloud-B → local-small, автоматический возврат на local-first после восстановления, видимый журнал переключений и причин | P2 | OPEN |

Горизонт B — скиллы и MCP («руки и глаза агента»):

| R-ID | Orig | Задача | P | Статус |
|---|---|---|---|---|
| R-102 | SKILLS-01 | Система скиллов: каталог декларативных скиллов, манифест = заявка на capabilities (формат `<service>.<resource>.<action>`) + JSON-схема параметров + описание; исполнение только через Capability Gateway; регистрация и исполнение tools только через Gateway; песочница путей как в B9 (следует AI-01, не дублирует его) | P1 | OPEN после AI-01 |
| R-103 | SKILLS-02 | Desktop Skills (Windows): скриншоты, OCR локальной моделью, перечисление окон, UIA-автоматизация (клики/ввод) с allowlist целевых приложений; чтение/запись буфера обмена как READ/WRITE-capabilities; каждое действие на экране — подтверждаемое capability | P2 | OPEN после R-102 |
| R-104 | SKILLS-03 | File Skills: чтение, поиск, сравнение и организация файлов проекта и пользовательских папок в границах guards.py-песочницы; никакого произвольного shell — только allowlist-операции как capabilities; symlink/reparse отклоняются | P1 | OPEN после R-102 |
| R-105 | MCP-01 | drmAIcu как MCP-server: внешние IDE получают доступ к диагностике, состоянию обновлений, repos READ; только READ на первом этапе | P2 | OPEN после LOCAL-01 |
| R-106 | MCP-02 | MCP-клиент: подключение внешних MCP-servers (fs, screen, browser, git), mapping tools → capabilities с классификацией доступа | P2 | OPEN после R-102 |

Горизонт C — голос:

| R-ID | Orig | Задача | P | Статус |
|---|---|---|---|---|
| R-107 | VOICE-01 | Локальный ASR: faster-whisper (или аналог) локально, выбор модели/языка, VRAM-учёт | P2 | OPEN после LOCAL-01 |
| R-108 | VOICE-02 | Локальный TTS: Piper (или аналог) для голосовых ответов агента, выбор голоса, регулировка скорости, офлайн | P3 | OPEN после R-107 |
| R-109 | VOICE-03 | Активация: push-to-talk в панели как обязательный минимум v1; wake-word (openWakeWord или аналог) — опция, отключаемая владельцем, с индикатором в UI | P3 | OPEN после R-107 |
| R-110 | VOICE-04 | Голосовой агентный цикл: речь → ASR → intent → структурированное действие через Gateway (AI-01) → подтверждение WRITE/CRITICAL голосом/на экране → исполнение → TTS-отчёт; полная корреляция в журнале; голос НЕ получает отдельный прямой путь, минуя Gateway | P2 | OPEN после AI-01 + R-107 |

Горизонт D — вайб-кодинг с роутингом моделей:

| R-ID | Orig | Задача | P | Статус |
|---|---|---|---|---|
| R-111 | VIBE-01 | Мульти-модельный пайплайн: генерация варианта патча → локальная проверка (tsc/pytest по затронутой области) → судья (следует AI-03, не дублирует) → Применение в PATCHMASTER → превью → apply; смена модели/провайдера на любом шаге прозрачна и логируется | P1 | OPEN после AI-03 |
| R-112 | VIBE-02 | Роутинг по лимитам: автоматический перебор цепочки провайдеров при исчерпании daily/weekly квот (LIM-01), предпочтение локальным моделям, облако — после последнего локального лимита, с видимой пометкой приватности; роутинг моделей внутри одной задачи не меняет лимит — счётчик ведётся по провайдеру | P2 | OPEN после R-100 + R-111 |
| R-113 | VIBE-03 | Контекст-сборщик вайб-задачи: только нужные файлы ROADMAP/HANDOFF/продуктовые документы (следует AI-04), чек-лист версионирования в промпт-пакете, защита от утечки секретов и персональных данных в промпт | P2 | OPEN после AI-04 |

Горизонт E — зрелость экосистемы (только после стабилизации A–D):

| R-ID | Orig | Задача | P | Статус |
|---|---|---|---|---|
| R-114 | ECOS-01 | OS-песочница для сторонних плагинов и скиллов (Windows AppContainer/restricted token, Linux namespaces/seccomp) с независимыми тестами запрета доступа к файлам и сети; отдельное решение вендора после аудита рисков | P3 | DEFERRED |
| R-115 | ECOS-02 | Локальная память агентов: RAG по docs/ и истории задач, embeddings локальной моделью, источник к каждой выборке виден пользователю, недоверенный текст не расширяет полномочия (≈ MEM-домен chatgpt, см. §12) | P3 | DEFERRED |
| R-116 | ECOS-03 | Marketplace скиллов — не раньше ECOS-01; по-popытке навязать утверждённому владельцу (ADR-07) | P3 | DEFERRED |

Приёмка горизонта A (из источника): запрос при включённом no-cloud не покидает loopback (проверяется сетевым стеком, не чтением кода); исчерпание лимита переключает цепочку без ручного вмешательства и фиксируется в журнале; подтверждения WRITE/CRITICAL работают одинаково для любой модели и провайдера; в CI — только fake servers, без реальных сетевых вызовов.

### 9.2 Домены, этапы и безопасность (источник: ROADMAP_chatgpt.md) — R-117..R-147

Десять доменов (каждый — самостоятельная ось развития):

| R-ID | Домен | Суть |
|---|---|---|
| R-117 | LOCAL | Полноценная локальная AI-платформа: модели, запуск, телеметрия, VRAM |
| R-118 | ROUTE | Интеллектуальная маршрутизация: profiles, fallback, квоты, стоимость |
| R-119 | MEM | Память и знания: Task Workspace, индексация проекта, RAG |
| R-120 | SKILL | Система навыков поверх capabilities |
| R-121 | MCP | Стандартизированный инструментальный слой (клиент + сервер) |
| R-122 | VIBE | Рабочая среда AI Coding Agent: Task Workspace, Live Activity, объяснимость выбора |
| R-123 | OBS | Наблюдаемость: события, метрики, live trace |
| R-124 | VOICE | Голосовой интерфейс (push-to-talk в первую очередь, wake word позже) |
| R-125 | DESK | Понимание экрана и управление ПК |
| R-126 | AUTONOMY | Управляемая автономность: READ auto / WRITE confirm / CRITICAL отдельно |

Десять этапов реализации (последовательность, не фазы с датами):

| R-ID | Этап | Главный результат |
|---|---|---|
| R-127 | Этап 0. Стабилизация | Чистая Windows-машина → doctor → первый локальный ответ ≤ 15 мин |
| R-128 | Этап 1. Local AI Core | Локальный запуск, переключение по лимитам, живой трейс |
| R-129 | Этап 2. Model Router | Router v0 (цепочки, fallback по ошибкам, circuit breaker) + контактные тесты на fake-бэкендах |
| R-130 | Этап 3. Memory & Knowledge | Память проекта без утечек секретов |
| R-131 | Этап 4. Skills | 20 типовых файловых задач выполняются локально с ≥ 90% успеха, ни одно деструктивное действие без подтверждения, полный откат любой операции |
| R-132 | Этап 5. MCP | Внешние инструменты подключаются через контролируемый шлюз |
| R-133 | Этап 6. Vibe Coding | Продуктивность при patch+тесты+контроль пользователя сохраняется в PROD-режиме |
| R-134 | Этап 7. Voice | Голосовой ввод/вывод стабильный, приватность сохраняется |
| R-135 | Этап 8. Desktop Agent | Экранные действия точные, безопасные |
| R-136 | Этап 9. Автономные сценарии | Долгие сценарии с kontrolем пользователя и понятными лимитами |

Критерии готовности каждой initiatives (10 полей, из §9 источника):

| R-ID | Поле |
|---|---|
| R-137 | Problem — какую проблему решает |
| R-138 | Scope — что входит в первую версию |
| R-139 | Dependencies — необходимые компоненты и контракты |
| R-140 | Security — требуемые права и локальные проверки |
| R-141 | Acceptance Criteria — наблюдаемые критерии завершения |
| R-142 | Tests — unit, integration, regression и security-тесты по параметрам |
| R-143 | Observability — новые события и метрики |
| R-144 | Failure Modes — поведение при отказе runtime/модели/сети/инструмента |
| R-145 | Rollback — отключение или откат функции |
| R-146 | User Approval — действия, требующие участия пользователя |

Безопасность (модель уровней, из §7 источника) — применяется ко всем доменам:

#### R-147 · Безопасность: READ/WRITE/CRITICAL + обязательные свойства
- **Суть:** READ — чтение разрешённых данных/просмотр/поиск (разрешено только в scopes); WRITE — изменение файлов и данных (подтверждение + узкая политика); CRITICAL — удаление, необратимые операции, внешняя отправка, системные изменения (отдельное явное подтверждение). Точная классификация должна соответствовать существующей модели безопасности.
- **Обязательные свойства:** deny-by-default для новых инструментов; минимальные полноценные разрешения; проверка scopes на стороне Gateway, не только в UI; отдельное подтверждение опасных действий; аудит агента и инструментов; защита от prompt injection в документах, страницах, результатах инструментов; ограничения доступа к файловой системе; изоляция выполнения кода и команд; безопасная обработка секретов; запрет неявного cloud fallback; возможность остановки; тесты разрешённых и повышенных прав.

Критерии успеха продукта (из §11 источника): работа с локальными моделями как с управляемым набором специализаций; автоматический выбор модели по типу задачи; локальные документы и код без облака; создание и запуск Skills; MCP-инструменты через контролируемый шлюз; агент мультиагентную работу на проектом; действия видны онлайн; diff, тесты и артефакты при изменениях; управление системой голосом; работа на экране и контроль пользователя при опасных действиях; переключение облачных моделей только по выбранным правилам и бюджету. Главный критерий — не количество моделей, а надёжность: drmAIcu помогает завершить реальные задачи при сохранении приватности, контроля и предсказуемости.

### 9.3 Этапы 1–14 и инженерные артефакты (источник: ROADMAP_claude.txt) — R-148..R-161

| R-ID | Этап | Срок (ориентир источника) | Главный результат |
|---|---|---|---|
| R-148 | 1. Ядро: локальные модели + маршрутизатор + квоты | мес. 1–2 | Локальный запуск, переключение по лимитам, живой трейс — ПРИОРИТЕТ ВЛАДЕЛЬЦА |
| R-149 | 2. Skills + MCP | мес. 2–4 | 20 типовых файловых задач локально с ≥ 90% успеха, без деструктива без подтверждения, полный откат |
| R-150 | 3. Голос | мес. 3–6 | VAD + STT + TTS локально, стабильный голосовой ввод/вывод |
| R-151 | 4. Управление интерфейсом («глаза и руки») | мес. 5–9 | UI-автоматизация + локальная vision-модель |
| R-152 | 5. Вайб-кодинг и переключение моделей по лимитам | мес. 4–8, параллельно | Продуктивность patch+тесты при контроле пользователя |
| R-153 | 6. Память, знания, персонализация | мес. 8–12 | Память проекта без утечек |
| R-154 | 7. Продукт и экосистема | мес. 10–15 | Плагины, маркетплейс, расширения |
| R-155 | 8. Расширение | мес. 15–24 | Масштабирование |
| R-156 | 9. Сквозные тесты всех этапов | непрерывно | Регрессия по всем этапам |
| R-157 | 10. Сводная таблица этапов | — | Таблица этап/срок/результат (см. источник) |
| R-158 | 11. Сквозной аудит всех этапов | непрерывно | Полная сводка: VRAM/latency/ключи/спецификация/декодирование — продуктивность при реальных задачах |
| R-159 | 12. Неделя 1: Backend ABC + адаптеры llama.cpp и Ollama + doctor + реестр моделей | неделя 1 | `chat(), stream(), embed(), health(), capabilities()` (tool-calling, vision, JSON-mode, max_ctx) — единый контракт всех бэкендов |
| R-160 | 13. Открытые вопросы для валидации | до старта | 8 вопросов §13 источника — см. §12.3 ниже |
| R-161 | 14. Связка с ROADMAP.md | — | Смежный чек-лист: список «реализованных» модулей, correspondence с существующими пунктами ROADMAP.md (добавить ссылки «расширяет: ...») |

Инженерные артефакты источника (используются как референсы при реализации, см. §12):

- **Backend ABC** (R-159): `chat(), stream(), embed(), health(), capabilities()` — единый контракт; адаптеры: llama.cpp / Ollama / LM Studio / universal / vLLM.
- **VRAM-таблица классов моделей (ориентир 24 GB):** быстрый chat/маршрутизация/интенты 3–8B instruct Q4-Q6 — 3–7 GB (низкая латентность); основной ассистент 12–14B dense или MoE ~30B (активных 3–4B) Q4_K_M — 9–20 GB; кодинг 14–32B coder Q4 — 10–22 GB (16 GB — 14B, 24 GB — ~30B Q4 с суммарным контекстом); vision/GUI-агент VLM 7–8B Q4-Q8 — 6–10 GB; эмбеддинги/реранкер 0.1–1B — 0.3–1.5 GB (можно на CPU); draft-модель 0.5–1.5B — +1 GB (ускорение кодинга +30–100%). Правило: KV-cache тоже занимает VRAM; использовать квантизацию KV, flash-attention, частичный offload на CPU.
- **Router YAML (hot-reload)** — профили `private` (allow_cloud: false, chain: [local.fast, local.main]), `balanced` (chain: [local.main, cloud.cheap, cloud.strong]), `vibe_coding` (chain: [cloud.strong_primary, cloud.strong_secondary, local.coder]); fallback on [rate_limit, quota_exhausted, timeout, 5xx, context_overflow], cooldown_s: 60, max_hops: 3; escalation on [tool_call_invalid_x2, self_check_failed, user_thumbs_down]; «сухой прогон» `router explain "<запрос>"`. **Конфликт с ADR-12 (429-only): см. §12.1.**
- **Quota Ledger (SQLite):** provider, model, window (minute/day/week), used_tokens, used_requests, limit, reset_at; источники истины — rate-limit заголовки ответов API (429/Retry-After → локальный подсчёт токенов → ручная настройка); budget: дневной/недельный расход с hard-stop; CLI `drmaicu usage` + экспорт CSV.
- **Event Bus:** plan.created, step.started, tool.call, tool.result, file.diff, screen.snapshot, router.switch, quota.warning, confirm.request, error, done.
- **Safety Layer:** политики, подтверждения, песочница, журнал, kill-switch.
- **Первые 30 дней:** неделя 1 — Backend ABC + адаптеры + doctor + реестр; неделя 2 — Router v0 + контактные тесты на fake-бэкендах; далее — skills/MCP/голос по этапам.

## 10. Метрики, наблюдаемость и Definition of Done

### 10.1 10 ключевых метрик Vision 4.x (источник: ROADMAP_z.md §18)

Все метрики local-collected, export без raw secrets (per OBS-01 R-024 и STORAGE_CONTRACT §6), интеграция с существующими событиями OBS-01. Цели по фазам B → C → E.

| Метрика | Что измеряет | Цель (B → C → E) | Источник | Интеграция с legacy |
|---|---|---|---|---|
| `local_model_utilization_rate` | % задач, выполненных локальной моделью | 80% → 90% → 95% | `agent_engine` log + `router/failover.py` | OBS-01 structured events |
| `cloud_quota_burn_rate` | Tokens/hour per provider (free-tier) | < 30k tok/h (Groq free) | `router/quota_tracker.py` | OBS-01 + provider API headers |
| `voice_e2e_latency_p50` | ASR + LLM + TTS end-to-end | 1500 → 1000 → 800 ms | `voice/loop.py` timestamps | OBS-01 |
| `voice_e2e_latency_p95` | Tail latency voice loop | 4000 → 3000 → 2500 ms | `voice/loop.py` timestamps | OBS-01 |
| `asr_wer` | WER на русском тестовом наборе (Common Voice RU) | 12% → 8% → 6% | ASR test fixtures | OBS-01 (test runs logged) |
| `computer_use_success_rate` | % успешных экранных действий без wrong-element | 60% → 75% → 90% | `screen/validation_gate.py` log | OBS-01 |
| `vibe_first_iteration_success` | % задач без retry | 40% → 55% → 75% | `vibe/loop.py` task outcomes | OBS-01 |
| `skill_execution_latency_p50` | Skill load + first tool call | 200 → 100 → 80 ms | `skills/loader.py` + `executor.py` | OBS-01 |
| `mcp_tool_call_latency_p50` | MCP round-trip latency | 150 → 100 → 60 ms | `mcp/client.py` + `mcp/server.py` | OBS-01 |
| `vram_budget_utilization` | % VRAM занято загруженными моделями (LLM+ASR+VLM+TTS) | < 85% sustained | Footer.tsx (существующий) + model registry | существующая метрика в Footer |

Дополнительно: `quota_exceeded_events_per_day` (cloud 429 count per provider), `auto_loop_tasks_per_hour` (Phase E), `sandbox_violations_blocked` (Phase D).

**Правила метрик:** 1) локально собираются, не покидают машину; 2) export без raw secrets; 3) bounded retention (расширение OBS-01); 4) видны в UI (Footer и/или новая вкладка «Метрики»); 5) не видны — значит, изменён журнал/измерение (метрики не должны «исчезать»).

### 10.2 Definition of Done (унаследован от legacy §10 + расширен для Vision 4.x)

Legacy DoD (для Phase A): Одна задача = один PR с полным комплектом: код, тесты (unit/integration/regression/security по параметрам), CHANGELOG (CRLF), ROADMAP-статус, HANDOFF при смене агента; «зелёный» CI на двух ОС; ручная проверка на Windows/MEGA; rollback-план; обновлённая документация.

Vision 4.x DoD (для R-033..R-161, из ROADMAP_z.md §20): статус PROPOSED → IN_PROGRESS → REVIEW → DONE; приоритеты P0/P1/P2/P3 внутри фаз; каждая задача проходит 10 полей готовности (R-137..R-146: Problem, Scope, Dependencies, Security, Acceptance Criteria, Tests, Observability, Failure Modes, Rollback, User Approval; метрики из §10.1 измеряются до и после; PR-ссылка и версия — в карточке при DONE.

## 11. Совместимость с Phase A (что НЕ ломается) — источник: ROADMAP_z.md §19

- **PATCHMASTER (R-009/R-010/R-011):** не меняется. Единственный путь AI-правок исходников; формат манифеста без миграции.
- **Plugin System v1.2 policy (R-016/R-017):** текущая политика плагинов сохраняется; markdown-first skills (R-038) — надстройка, не замена; Python-плагины v1.2 остаются для low-level tools.
- **Новые capabilities:** добавляются только через Capability Gateway (R-018) с классификацией READ/WRITE/CRITICAL; список новых capabilities утверждает владелец.
- **Browser-origin guard (R-014):** loopback + Origin-проверка для всех mutating API сохраняется; WRITE-endpoints требуют валидный Origin (require_origin=True).
- **STORAGE_CONTRACT v1.0 (R-012):** новые хранилища (skills, quota ledger, event log, voice cache, screen cache, agent checkpoints) регистрируются в контракте: owner, schema, atomic replace, fail closed на unknown schema.
- **HANDOFF правила:** HANDOFF остаётся правилами передачи агента (docs/HANDOFF.md); не документ планирования.
- **CI (R-026..R-029):** расширяется, не ломается: добавляются fake-server тесты для router/skills/MCP/voice, без реальных сетевых вызовов; CHANGELOG остаётся CRLF; docs_hygiene покрывает новые MD.
- **ADR-01..08:** все сохраняются (см. §2.1).

## 12. Спорные узлы и открытые вопросы

### 12.1 Конфликт без большинства: триггер переключения роутера (ADR-12)

- **Вариант A (z, ADR-12, решение владельца 28.11.2026, R-053):** переключение local→cloud ТОЛЬКО по cloud quota 429. Внутри local — никогда автоматически.
- **Вариант B (claude, §9.3):** fallback on [rate_limit, quota_exhausted, timeout, 5xx, context_overflow], cooldown 60 s, max_hops 3 + профили private/balanced/vibe_coding (vibe_coding начинает с cloud.strong_primary).
- **Статус:** спорный узел, оба варианта сохранены дословно. Решение за владельцем при старте Phase C (R-050..R-053). По умолчанию действует вариант A (ADR-12).
- **Реализация (lane4 FAILOVER, issue #109, R-052/R-053 DONE):** строго вариант A — `core/router/triggers.py` (`classify_error` → `quota_429` только при HTTP 429; timeout/5xx/context_overflow/abort переключения не вызывают), `core/router/failover.py` (цепочка local → cloud free → cloud paid opt-in, circuit breaker cooldown 60 с / max_hops 3, журнал data/router/journal.jsonl + OBS router.* с correlation IDs), REST `api/routes_failover.py` (`router explain` = `GET /api/failover/explain`), UI FailoverTab; YAML-fallback-списка профилей НЕТ.

### 12.2 Согласованные разногласия (зафиксированы, единого решения нет)

- **Marketplace:** z — локальный marketplace в Phase E (R-062/R-063) с signing; kimi — ECOS-03 DEFERRED, не раньше ECOS-01 (R-116); ADR-07 — вне v1.0. Согласовано: локально, после песочницы, без автопубликации.
- **MEM-домен (chatgpt R-119) ≈ ECOS-02 (kimi R-115):** локальная память/RAG агентов — DEFERRED у обоих; реализуется после стабилизации A–D.
- **ADR-06 (GitHub App / PR-Issues manager):** DEFERRED, не предлагается заново без новой инициативы.
- **Профили роутера (claude YAML):** private/balanced/vibe_coding — принята как инженерный артефакт (hot-reload YAML), но семантика «vibe_coding начинается с облака» конфликтует с ADR-09/ADR-12; в Phase C profile `vibe_coding` будет начинаться с local.coder (согласовано с local-first).

### 12.3 Открытые вопросы claude §13 (8 шт., для валидации владельцем)

1. Какие облачные провайдеры/ключи реально доступны (для ценообразования Quota Ledger)?
2. Нужен ли русский как основной язык интерфейса голосом (влияет на выбор моделей STT/TTS/LLM)?
3. Допустим ли Docker/WSL2 в стеке, или строго нативный Windows?
4. Лицензионные ограничения на модели (только permissive или любые open-weights)?
5. Приоритет приватности: допустима ли отправка скриншотов в облако какому-то вообще провайдеру?
6. (из §12 источника) Handoff-пакет при переключении агента: цель, план, выполненные шаги, текущие диффы, открытые проблемы, ключевые файлы — всё в едином формате (это уже правило ADR-05, подтверждено).
7. Список «реализованных» модулей — должен соответствовать существующим пунктам ROADMAP.md (добавлять ссылки «расширяет: ...»).
8. Первые 30 дней: фокус на ядре (этап 1) — подтверждено владельцем как ПРИОРИТЕТ.

### 12.4 Открытые вопросы chatgpt §13 (5 рекомендаций, не утверждённых)

1. Продуктовый фокус: Local AI IDE / Workstation или Desktop Assistant — решить до Phase B.
2. Облако: Local-First с cloud fallback (по умолчанию) vs гибрид с явным управлением политиками — вариант 1 принят (ADR-09/ADR-16).
3. Управление ПК: READ в scopes; WRITE с Control User; CRITICAL с отдельным подтверждением — принято (см. §1, принцип 2).
4. Голос: Push-to-Talk сначала; Wake Word позже как опция — принято (R-034/R-109).
5. Coding Agent: изоляция области patch и тесты; сохранение контроля пользователя у утверждённого вендора — принято (R-054, PATCHMASTER-only).

### 12.5 Спорные узлы внутри карточек (inline)

- R-053 (LLM-ROUTER-04): см. §12.1 — вариант A vs B.
- R-046 (SCREEN-01): Qwen2-VL vs LLaVA-NeXT — выбор при реализации по VRAM-таблице §9.3.
- R-033 (VOICE-01): faster-whisper medium vs large-v3 для потока — гибрид принят (ADR-14), пропорции — при реализации.
- R-073 (LOC-06): встроенный llama.cpp — DEFERRED до доказательства потребности реестром R-072.

## 13. История решений (журнал, append-only)

| Запись | Дата | Решение |
|---|---|---|
| BASE-3193 | 27.11.2026 | База: main `31068c0` (merge PR #72), v3.19.7; PR #61/#62 (v3.17.0) приняты и проверены на Windows/MEGA |
| DOC-BOOT | 27.11.2026 | Документы приведены к порядку: ROADMAP — единый операционный план, HANDOFF — правила передачи агента (ADR-05) |
| PATCH-03..06 | 27–28.11.2026 | JSON-патчи: PR #68 (patch 173), далее 175/176 — diff rev/validate + подпись/хеш в манифесте (R-011) |
| UPD-05 + CI-01 | 28.11.2026 | v3.19.6: постоянные отчёты Update Manager + реальные frontend-тесты в CI; в main через PR #75 (из закрытого #71) |
| PR #68 | 28.11.2026 | JSON-патч 173 в main |
| OBS-02 | 28.11.2026 | v3.19.7, PR #72: постоянные отчёты/история операций в main |
| UPD-01 | 28.11.2026 | v3.19.8, PR #74: read-model версий (running/installed/target), верифицированный remote |
| UPD-06 saga | 28.11.2026 | PR #76 (реестр намеренных удалений + skip-worktree) → #77 (staged-deletions `D ` + restore-fallback) → #78 (убран постоянный skip-worktree, stash с `:(exclude)`) → **PR #79: полный откат UPD-06** (v3.19.12, draft) + сохранены restore-fallback и manual-запись в истории обновлений (фикс «Последнее успешное обновление»). Решение владельца: git/Sync пушит удаления как раньше, никакого журнала намеренных удалений |
| VISION-3.0-INIT | 28.11.2026 | Принят umbrella Vision 4.x (ROADMAP_z.md ред. 3.0): фазы B–E, ADR-09..16, 10 KPI |
| CONSOLIDATION-001 | 28.11.2026 | Этот документ: консолидация 6 источников roadmap + backlog Phase A в единый план R-001..R-161; ADR-01..16 сохранены; `docs/ROADMAP.md` не изменён; `docs/roadmap/` удаляется отдельным шагом после merge этого PR |
| LANE-A-CI-00 | 28.11.2026 | R-026 (CI-00) DONE: зелёный baseline CI — `.gitattributes` `docs/CHANGELOG.md text eol=crlf` + `ci.yml` (pytest ubuntu+windows, typecheck/build); guard-тесты в `tests/test_docs_hygiene.py`; падение run 46043319757 на Ubuntu (`test_changelog_is_crlf`) закрыто commit d3b51df |

| LANE-B-UPD-02/03 | 28.11.2026 | R-002/R-003 AUDIT→DONE: draft PR #87 (vibe/lane-b-updater-df2011) — фактическая версия статического frontend (dist fingerprint/assets) в read-model, структурированная диагностика /api/updates/diagnostics, единый источник обновлений и патчей /api/updates/overview, frontend_fingerprint в journal/history и проверка при restart |

| LANE-B-PATCH-01/02 | 28.11.2026 | R-009/R-010 AUDIT→DONE: draft PR #91 (vibe/lane-b-patchmaster-df2011) — multi-file snapshot (tsc на overlay всех изменяемых файлов) отклоняет до записи; stale preview (snapshot_id/expected_sha из UI), cross-process TX_LOCK, journal schema, ротация бэкапов с учётом pending recovery, /api/patches/recover |
| LANE-C-STORE-FILE | 28.11.2026 | R-012/R-013 AUDIT→DONE: STORAGE_CONTRACT §8.1 (полная инвентаризация хранилищ, envelope owner+schema_version, atomic replace, fail closed на unknown schema), FILE-01 symlink/reparse (категория link, отказ в delete/archive/restore) + restore_conflict с backup; guards.py (atomic_write_json/load_json_storage/storage_write_guard/is_link_or_reparse), api/routes_project.py, ProjectTab.tsx, tests/test_persist_degrade.py + tests/test_architecture_hardening.py; ветка vibe/lane-c-store-file-df2011 |
| LANE-C-GIT-SYNC | 28.11.2026 | R-007 AUDIT→DONE: branch/upstream identity в repo_sync (fail closed на detached HEAD и без upstream), шаг push_verified (upstream == HEAD после push), identity_after_pull; advisory locks и snapshot race подтверждены новыми тестами tests/test_sync_reliability.py; plugins/repos/repos_service.py + RepositoriesTab.tsx; ветка vibe/lane-c-git-sync-df2011 |
| LANE-C-SEC | 28.11.2026 | R-014/R-015 → DONE: api/shared.py (check_local_browser_request, local_origin_guard middleware require_origin=True, redact_text в log()+audit, audit_mutating_routes) + main.py (только подключение middleware) + api/routes_system.py (MD-endpoints: origin guard, symlink/reparse, atomic write; GET /api/security/audit); tests/test_security_guard.py (13 тестов); ветка vibe/lane-c-sec-df2011 |
| LANE-A-PLUG-01 | 28.11.2026 | R-016 (PLUG-01) AUDIT→DONE: Plugin System v1.0 принята — `core/plugins/` (registry, loader, permissions, confirmations single-use token TTL 15 мин + params-hash, Resource Governor), `docs/PLUGIN_SYSTEM.md` + `docs/PLUGIN_API_CONTRACT.md`, `PluginsTab.tsx`, `tests/test_plugins*`; аудит-тест `tests/test_plugins_v1_audit.py` |
| LANE-A-AI-01 | 28.11.2026 | R-018 (AI-01) DONE: Capability Gateway агента — `agent_engine.py` (`CapabilityGateway`: capability ID, schema-validated params, READ auto / WRITE-CRITICAL confirm, single-use token TTL 15 мин + params-hash; délégation `<plugin>.<cap>` в gateway плагинов), REST `api/routes_agents.py` (`/api/agents/capabilities`, `/exec`, `/confirmations`), `api/routes_providers.py` (`/api/providers/capabilities`), UI AgentsTab/ProvidersTab/ModelsTab; тесты `tests/test_plugins_ai_gateway.py` (11) |
| LANE-A-AI-04 | 28.11.2026 | R-021 (AI-04) DONE: bootstrap-контекст агента ROADMAP+HANDOFF — allowlist `BOOTSTRAP_DOCS` в `agent_engine.py` (`read_bootstrap_doc`/`bootstrap_context`, read-only через safe_path, лениво — не в дефолтный system prompt), REST `GET /api/agents/bootstrap-context` в `api/routes_agents.py`, UI-кнопка в AgentsTab; тесты `tests/test_plugins_ai04_bootstrap.py` (4) |
| LANE2-CI-OPS | 28.11.2026 | R-028/R-029/R-030 → DONE (ветка `vibe/lane2-ci-ops-df2011`, draft PR): CI-02 — `tests/test_e2e_api.py` (e2e REST через TestClient: `GET /api/updates/overview` read-only, origin-guard 403 без Origin, `GET /api/agents/capabilities`, `GET /api/security/audit`; FastAPI-app в fixtures, main.py/nicegui не импортируется) + job `Integration (pytest)` в `.github/workflows/ci.yml` (ubuntu+windows, slim-deps без nicegui); CI-03 — адаптивный gate: job `change-scope` (path-filter; PR только `docs/**/*.md` → docs-gate `test_docs_hygiene`/`test_docs_api`, иначе полный `pytest tests`), полный suite в nightly (schedule cron) и по label `full-ci`, политика в PR body, guard-тесты `tests/test_ci_gate.py`; OPS-01 — `scripts/smoke_windows.ps1` (ASCII-only, no BOM, `& git $args`, dry по умолчанию, `-Apply` в IDLE) + чек-лист `docs/OPERATIONS.md` + CI job `ops-smoke-parse` (только `Parser::ParseFile` + ASCII/no-BOM, без запуска) |
| LANE2-UX | 28.11.2026 | R-004/R-008/R-022/R-023 → DONE: UPD-04 (шаги прогресса, RU-подписи, block-инструкции, read-only `update_available` в overview), GIT-UX-01 (identity-warnings fail closed, `detached` в status/preview, RU-шаги Sync, push_verified-чип), UI-01 (typed контракты `src/types/index.ts` + декомпозиция UpdateWizardTab → `src/components/updates/`), UI-02 (новые `src/components/ui/`: ConfirmDialog/NoticeBanner/ProgressBar/StatusChip); тесты `tests/update_presentation.test.mjs` + `tests/test_ui_presentation.test.mjs`; ветка `vibe/lane2-ux-phase-a-df2011` |

| LANE2-AI-PLUG-OBS-DOC | 28.11.2026 | Issue #96, ветка `vibe/lane2-ai-plug-obs-doc-df2011` (draft PR): R-017/R-019/R-020/R-024/R-031/R-032 AUDIT→DONE — PLUG-02 диагностика плагинов (`core/plugins/manager.py` self_check/health_all/manifest_versions, `api/routes_plugins.py` read-only `/api/plugins/{diagnostics,health,manifests}`, один include_router в main.py, PluginsTab «Диагностика»), AI-02 протоколы провайдеров (`PROVIDER_PROTOCOL_META`, `provider_protocols`/`fallback_chain`, TTFT в core/obs, `GET /api/providers/protocols`, ProvidersTab/ModelsTab), AI-03 council/judge/pipeline provenance (`JUDGE_CRITERIA`, `judge_verdict`, meta provenance, `GET /api/agents/runs`, AgentsTab), OBS-01 `core/obs.py` + `/api/obs/events` + `/api/obs/metrics` + `docs/OBSERVABILITY.md`, DEP-01 аудит зависимостей (package-lock пересобран, requirements-dev.txt, README), DOC-01 docs_hygiene расширен; тесты test_obs/test_plugins_diagnostics/test_ai02_protocols/test_ai03_council/test_deps_audit |

| RELEASE-3.19.14 | 28.11.2026 | Phase A закрыт: 31/32 DONE + R-006 REVERTED (решение владельца); PR #97–#99 (lane2: CI/OPS, UX, AI/PLUG/OBS/DOC) смержены в main; релиз v3.19.14; далее Phase B (R-033..R-045): SKILL-01/02 → MCP-01 → VOICE |
| HOTFIX-3.19.15 | 28.11.2026 | updater шаг 2: park large untracked (>32MB) вне stash/bundle, _BACKUP_TIMEOUT=600, active_step backup:park/stash/bundle; возврат в prepare/recover |
| LANE3-VOICE | 28.11.2026 | Issue #102, ветка `vibe/lane3-voice-phase-b-df2011` (draft PR): R-033..R-037 PROPOSED→DONE — `core/voice/` (store/asr/vad/tts/loop), `api/routes_voice.py` (+1 строка в `api/__init__.py` ALL_ROUTERS), `src/components/tabs/VoiceTab.tsx` + TabId 'voice' + кнопка в Header, `data/voice/` (README + models.json; бинарники/ключи в .gitignore), `docs/VOICE.md`, `tests/test_voice_*.py` (моки ASR/TTS, без скачиваний); ROADMAP §4.1 R-033..R-037 → DONE; CHANGELOG append; local-first VRAM-aware (tiers + LRU eviction ≥85%), cloud ASR только opt-in (R-037); CI green (pytest + typecheck/build) |
| LANE3-MCP | 28.11.2026 | Issue #101, ветка `vibe/lane3-mcp-phase-b-df2011` (draft PR): R-042..R-045 (MCP-01..04) DONE — `core/mcp/` (client.py MCP client adapter: внешние MCP-servers → capabilities `mcp.<server>.<tool>` в Capability Gateway R-018, classification read/write/critical, default CRITICAL; server.py экспорт drmAIcu как MCP-server для IDE, stdio `python -m core.mcp.server` + streamable/SSE, только READ на первом этапе; transports.py stdio+SSE+streamable, launch/stop/health, SSRF validate_url + loopback-only, malformed-ответы не роняют ядро; auth.py единый identity, sync permissions, изоляция секретов env, redaction), REST `api/routes_mcp.py` + ALL_ROUTERS, UI `McpTab.tsx` + TabId `mcp` + Header, `data/mcp/servers.json` (runtime, .gitignore), `docs/MCP_INTEGRATION.md`, тесты `tests/test_mcp_*.py` (34); mutating /api/mcp/* под origin-guard SEC-01, WRITE/CRITICAL MCP-операции через confirmation Gateway, метрика mcp_tool_call_latency_p50 ≤ 150 мс |
| LANE3-SKILL | 28.11.2026 | R-038..R-041 DONE (ветка `vibe/lane3-skill-phase-b-df2011`, draft PR, issue #100): markdown-first skills — `core/skills/**` (формат skill.md + tool.schema.json, loader/cache/hot-reload, exec `<skill>.<cap>` только через Capability Gateway), `api/routes_skills.py` (один роутер в ALL_ROUTERS), SkillsTab + TabId `skills`, seed `data/skills/repo-status/`, локальный индекс `data/skills/index.json` + импорт (diff rev/validate + sha256, injection отключён, ADR-07), `docs/SKILLS.md`; ROADMAP_CONSOLIDATED §4.2 → DONE; тесты `tests/test_skills_*.py` (35) |
| RELEASE-3.19.16 | 28.11.2026 | Phase B закрыт: R-033..R-045 все DONE; PR #103–#105 (lane3 VOICE/MCP/SKILL) смержены; релиз v3.19.16; далее Phase C (R-046..R-056): SCREEN/LLM-ROUTER/VIBE |
| HOTFIX-3.19.17 | 28.11.2026 | UI: header nav flex-wrap вместо overflow-x-auto — кнопки табов не уходят за край (после +3 табов Phase B) |
| LANE4-SCREEN-CAP | 28.11.2026 | Issue #106, ветка `vibe/lane4-screen-cap-phase-c-df2011` (draft PR): R-046/R-047 PROPOSED→DONE — `core/screen/{__init__,capture,vision,ocr}.py` (capture mss→pillow→pyautogui + stdlib-PNG + кэш shots MAX 20; vision Qwen2-VL tiers small/large через локальный Ollama, VRAM-aware pick_tier + eviction/unload при ≥85%, `describe() -> {text,elements,model,vram_mb}`; OCR цепочка tesseract rus+eng → PaddleOCR, `cer()`), `api/routes_screen.py` (+1 строка в `api/__init__.py` ALL_ROUTERS), `ScreenTab.tsx` + TabId `screen` + App.tsx + Header.tsx + types, `data/screen/{README.md,models.json}` + .gitignore runtime, `docs/SCREEN.md`, `tests/test_screen_*.py` (34, моки без моделей); ROADMAP §5.1 R-046/R-047 → DONE; CHANGELOG append (CRLF); local-first, облако — нет; CI green (pytest 658 passed + typecheck/build) |
| LANE4-SCREEN-AUTO | 28.11.2026 | Issue #107, ветка `vibe/lane4-screen-auto-phase-c-df2011` (draft PR): R-048/R-049 PROPOSED→DONE — `core/screen/automation.py` (SCREEN-03: UIA-first + vision-fallback, capabilities `screen.*` через Gateway R-018, WRITE→confirm / CRITICAL→token, batch fail-fast + abort, autonomous off) + `core/screen/gate.py` (SCREEN-04: VLM pre-check CRITICAL, wrong-element blocked, gauge computer_use_success_rate ≥ 60%), `api/routes_screen_auto.py` (+1 строка ALL_ROUTERS), `src/components/tabs/AutoTab.tsx` + TabId `auto` + Header, `data/screen/` runtime в .gitignore, `docs/SCREEN_AUTOMATION.md`, `tests/test_screen_auto_*.py` (56, моки UIA/vision); ROADMAP §5.1 R-048/R-049 → DONE; CHANGELOG append (CRLF); CI green (pytest 682 passed, 1 skipped + typecheck/build) |
| LANE4-ROUTER | 28.11.2026 | Issue #108, ветка `vibe/lane4-router-phase-c-df2011` (draft PR): R-050/R-051 PROPOSED→DONE — `core/router/` (matrix.py: lookup ≤ 5 мс, local-first ADR-12, VRAM-fit, record_result auto-update success-rate; quota.py: per-provider free-tier лимиты Groq 30k tok/h + 14.4k req/day и др., hard-stop по daily cost cap, ADR-16 headers, без silent paid-fallback), REST `api/routes_router.py` + ALL_ROUTERS, UI `RouterTab.tsx` + TabId `router` + кнопка в Header, `data/router/` (matrix.json + quota.json, envelope STORAGE_CONTRACT §8.1, .gitignore + README), `docs/ROUTER.md`, тесты `tests/test_router_*.py` (44, fake-server без реальных облачных вызовов); R-052/R-053 (failover.py/triggers.py) — отдельная lane4 FAILOVER |
| LANE4-FAILOVER | 28.11.2026 | Issue #109, ветка `vibe/lane4-failover-phase-c-df2011` (draft PR): R-052/R-053 PROPOSED→DONE — `core/router/{__init__,triggers,failover}.py` (failover-цепочка local → cloud free → cloud paid opt-in, триггер ТОЛЬКО quota 429 per ADR-12 §12.1, circuit breaker cooldown 60 с / max_hops 3, журнал data/router/journal.jsonl + OBS router.* с correlation IDs; matrix/quota от lane4 ROUTER #108 — ленивый опциональный import), `api/routes_failover.py` (+1 строка ALL_ROUTERS; read-only status/explain/metrics/journal + guarded POST simulate/run/paid-consent/reset-breakers), `src/components/tabs/FailoverTab.tsx` + TabId `failover` + кнопка в Header + типы в types/index.ts, seed `data/router/{README.md,providers.json}` (runtime config/consent/journal/keys — в .gitignore), `docs/FAILOVER.md`, `tests/test_failover_{triggers,chain,api,ui}.py` (fake-провайдеры 429/timeout/abort/5xx); SSRF validate_url на все исходящие URL, ключи только env/OS credential store, redaction SEC-02; ROADMAP §5.2 R-052/R-053 → DONE; CHANGELOG append; version bump — владелец релиза (v3.19.18 после 5 lanes Phase C) |
| LANE4-VIBE | 28.11.2026 | Issue #110, ветка `vibe/lane4-vibe-phase-c-df2011` (draft PR): R-054..R-056 PROPOSED→DONE — `core/vibe/` (`__init__` state/journal/confirmations, `loop.py` VIBE-01 vibe-coding loop с checkpoint/resume, `orchestrator.py` VIBE-02 multi-model + judge, `healing.py` VIBE-03 self-healing/escalation), `api/routes_vibe.py` (+1 роутер в ALL_ROUTERS), VibeTab + TabId 'vibe' + кнопка в Header, `data/vibe/` (README; state/journal/confirmations в .gitignore), `docs/VIBE.md`, `tests/test_vibe_*.py` (42, все внешние вызовы — моки); PATCHMASTER — единственный путь apply, CRITICAL — single-use confirmation token (TTL 15 мин, params-hash); ROADMAP §5.3 R-054..R-056 → DONE; CHANGELOG append |
| RELEASE-3.19.18 | 28.11.2026 | Phase C закрыт: R-046..R-056 все DONE; PR #111–#115 (lane4: SCREEN-CAP/SCREEN-AUTO/ROUTER/FAILOVER/VIBE) смержены; релиз v3.19.18; далее Phase D (R-057..R-061): AGENT + SANDBOX |
| LANE5-SANDBOX | 28.11.2026 | Issue #116, ветка `vibe/lane5-sandbox-df2011` (draft PR): R-060/R-061 PROPOSED→DONE — `core/sandbox/**` (`__init__.py` контракт lane8: `verify_package() -> {ok, reason, signer, hash}` fail closed, `SandboxPolicy`, `check_runtime()`; `windows.py` AppContainer/restricted token, `linux.py` namespaces+seccomp BPF, `policy.py` allowlist default-deny, `violations.py` journal + метрика `sandbox_violations_blocked`), `api/routes_sandbox.py` (+1 строка ALL_ROUTERS; mutating — origin-guard SEC-01, CRITICAL policy/allow — single-use confirmation token R-018), `src/components/tabs/SandboxTab.tsx` + TabId `sandbox` + App.tsx + Header.tsx, `data/sandbox/README.md` + .gitignore runtime, `docs/SANDBOX.md`, интеграция `core/plugins/worker_process.py` (worker в sandbox по политике плагина, fail closed) + `core/plugins/permissions.py` (`sandbox.net.<host>`/`sandbox.fs.<path>` allowlist), `tests/test_sandbox_*.py` (core/windows-моки/linux+seccomp+смоук/api-e2e/ui-контракты); ROADMAP §6 R-060/R-061 → DONE; CHANGELOG append (CRLF); CI green (pytest + typecheck/build) |
| LANE6-COUNCIL | 28.11.2026 | Issue #117, ветка `vibe/lane6-council-phase-d-df2011` (draft PR): R-057/R-059 PROPOSED→DONE — `core/agents/` (`events.py` EventBus: allowlist `plan.created/step.started/tool.call/tool.result/file.diff/screen.snapshot/router.switch/quota.warning/confirm.request/error/done` + `council.*`, emit+subscribe, ring buffer retention, JSONL `data/agents/events.jsonl` redaction SEC-02 + эмит в core/obs read-only; `council.py` `run_council(task, agents, judge_model=None) -> {verdict, votes, provenance}` + `stream_council` SSE — раунды на small локальной модели через `core/router` lookup read-only, вердикт judge на large; `provenance.py` sha256/agent-ref/votes), расширение `api/routes_agents.py` (`POST /api/agents/council` SSE + read-only `GET /api/agents/events` + SSE `GET /api/agents/events/stream`; mutating под origin-guard SEC-01), `src/components/tabs/AgentsTab.tsx` (панель Council Phase D + Event Bus trace + раунды/голоса в RunsPanel), `data/agents/README.md` + .gitignore runtime, `docs/AGENTS_COUNCIL.md`, `tests/test_agents_{events,council,api,ui}.py` (моки LLM, deterministic fixtures, journal council-раундов); ROADMAP §6 R-057/R-059 → DONE; CHANGELOG append (CRLF); version НЕ повышаем (владелец релиза — релиз v3.19.19 после merge lane5/lane7) |
| LANE7-LOOPS | 28.11.2026 | Issue #118, ветка `vibe/lane7-loops-phase-d-df2011` (draft PR): R-058 PROPOSED→DONE — long-running agent loops с checkpoint/resume (kill -9 → resume с последней контрольной точки, не с начала): `core/vibe/checkpoint.py` (`save_checkpoint(run_id, step, state)` / `load_checkpoint(run_id) -> dict|None` / `list_checkpoints()`), per-run файлы `data/vibe/checkpoints/<run_id>.json` (.gitignore; envelope STORAGE_CONTRACT §8.1 owner+schema_version, atomic write fsync, fail closed на unknown schema_version, no downgrade, path traversal в run_id отклонён); `core/vibe/loop.py` (checkpoint после каждого шага; resume восстанавливает run из checkpoint даже при потере state.json; CRITICAL resume — свежий single-use token), `api/routes_vibe.py` (read-only `GET /api/vibe/checkpoints`, checkpoint в run detail, `POST /api/vibe/runs/{id}/resume` + опц. `confirmation_token`), `src/components/tabs/VibeTab.tsx` (статус run + кнопка Resume + ckpt-чип), `tests/test_vibe_checkpoint.py` (kill -9 → resume эмуляция, atomic write, fail closed, e2e REST), `docs/VIBE.md` §5/§6/§9 + `data/vibe/README.md`; CHANGELOG append; версия НЕ повышена (запрещённая зона lane7; релиз v3.19.19 — после merge lane6 council + lane8) |
| LANE8-MKT | 28.11.2026 | Issue #119, ветка `vibe/lane8-mkt-phase-e-df2011` (draft PR): R-062/R-063 PROPOSED→DONE — локальный маркетплейс пакетов навыков: `core/skills/marketplace.py` + `core/skills/provenance.py` (HMAC-SHA256 подпись + hash в manifest.json, fail closed без подписи, sandbox-контракт core.sandbox lazy, revocation + provenance/audit), `api/routes_skills_marketplace.py` (`/api/skills/marketplace/*`, в ALL_ROUTERS перед skills_router), `data/skills/marketplace/` (gitignored кроме README), секция marketplace в SkillsTab, `docs/MARKETPLACE.md`, тесты `tests/test_skills_marketplace.py` (21); ADR-07: без публикации v1.0; R-065 исключён (DEFERRED per ADR-08), R-064 — следующая волна; версия НЕ повышена (релиз v3.19.19 за владельцем после lane5/lane7) |
| RELEASE-3.19.19 | 28.11.2026 | Phase D + MKT закрыты: R-057..R-063 все DONE; PR #120–#123 (lane5 SANDBOX, lane6 COUNCIL, lane7 LOOPS, lane8 MKT) смержены; релиз v3.19.19; далее R-064 (AUTO-01) и аудиты §8 |
| LANE11-UPD07 | 28.11.2026 | Issue #126, ветка `vibe/lane11-upd07-orphan-tmp-df2011` (draft PR): R-162 (UPD-07) PROPOSED→DONE — auto-clean orphan `journal.json.tmp` при терминальном state (`IDLE`/`COMPLETED`/`FAILED`; без `journal.json` — state из самого tmp, иначе `IDLE`) в `core/updater/manager.py` (`_load_journal(auto_clean_orphan_tmp=True)` + `_remove_orphan_tmp`: событие `orphan_tmp_removed` в journal, counter `updater.orphan_tmp_removed` в core.obs; mid-operation → 423 `journal_temp_orphan` сохраняется; read-only diagnostics — `auto_clean_orphan_tmp=False`); тесты `tests/test_updater_orphan_tmp.py`; ROADMAP §3 `### 3.12` R-162 DONE; CHANGELOG append (CRLF); version НЕ повышена (релиз v3.19.20 после merge lane11) |
| LANE12-SKILL2 | 29.11.2026 | Issue #127, ветка `vibe/lane12-skill2-r074-r075-df2011` (draft PR): R-074/R-075 OPEN→DONE — контракт скилла v2 (`core/skills/contract_v2.py`: ID/версия/класс доступа READ/WRITE/CRITICAL, schema-validated params, валидация при загрузке fail closed, миграция v1→v2 + обратная совместимость; регистрация в Gateway как capability — единый exec, не второе исполнение) + файловые скиллы (`core/skills/fileskill.py`: `files.read/list/search` чтение/поиск/обзор и `files.write`/`files.delete` строго в границах FILE-01 — safe_path-confinement без symlink-escape, symlink/reparse = keep, critical/system = CRITICAL, секреты не читаются; WRITE — только single-use confirmation token R-018, delete = CRITICAL); расширения `core/skills/{manager,models,marketplace}.py` (загрузка v2, exec `files.*`, unsigned local write file-скиллов → `marketplace_required` — rev/validate обязателен, signed marketplace install — ок), `api/routes_skills.py` (`GET /api/skills/contract`, `POST /api/skills/files/*`), UI SkillsTab (access-бейдж + панель «Файлы (FILE-01)»), `docs/SKILLS.md` §7; тесты `tests/test_skills_contract_v2.py` + `tests/test_skills_fileskill.py` (24); ROADMAP §8.3 R-074/R-075 → DONE; CHANGELOG append (CRLF); версия НЕ повышена (запрещённая зона lane12; релиз v3.19.20 — после merge lane10/lane11, параллельно lane13) |
| LANE13-MCP2 | 28.11.2026 | Issue #128, ветка `vibe/lane13-mcp2-external-df2011` (draft PR): R-077/R-078 OPEN→DONE — внешние MCP-серверы (stdio + HTTP/SSE): новый `core/mcp/external.py` (servers.json — STORAGE_CONTRACT §8.1 envelope owner "mcp", atomic write, fail closed на unknown schema, legacy-миграция; секреты ТОЛЬКО через `core/plugins/secrets.py` `mcp.<sid>.secrets.json` 0600, redaction SEC-02; `ExternalServerOps`: upsert/remove/enabled/restart/health_all/secrets write-only), `core/mcp/client.py` (envelope load/save, secrets-aware env, `headers` для HTTP, health_all/restart, `secrets_keys` в list_servers), `core/mcp/transports.py` (`validate_mcp_url(allowed_hosts)` — SSRF-guard loopback + allowlist, `HttpTransport(headers)`), `core/mcp/auth.py` (`sanitize_env(resolver)` — secrets store приоритетнее OS env, redaction headers), `api/routes_mcp.py` (GET `/api/mcp/health`, POST `/api/mcp/servers`, DELETE `/api/mcp/servers/{sid}`, POST `.../restart`, GET/POST/DELETE `.../secrets*` — mutating под origin-guard SEC-01), UI `McpTab.tsx` + `src/services/mcp.ts` + `src/types/index.ts` (add/delete/restart/health-all/secrets), `data/mcp/README.md` + .gitignore runtime, `docs/MCP_INTEGRATION.md` §7, `tests/test_mcp_external.py` (9: envelope fail closed, resolve_ref secrets→os_env, stdio env + HTTP headers из секретов через fake server, SSRF allowlist, CRUD, e2e REST); ROADMAP §8.3 R-077/R-078 → DONE; CHANGELOG append (CRLF); version НЕ повышаем (релиз v3.19.20 после merge lane10–lane12); CI green: pytest + typecheck/build |
| LANE9-AUTO | 29.11.2026 | Issue #124, ветка `vibe/lane9-auto-phase-e-df2011` (draft PR): R-064 PROPOSED→DONE — автономный долгий цикл поверх vibe+council+checkpoint: `core/vibe/auto.py` (`AutoLoop`: задача → план (LLM, deterministic fallback) → шаги = `VibeLoop.run` (generate→preview→self-check→[apply]) → council R-057 на спорных шагах → checkpoint R-058 после каждого шага → продолжение; kill-switch `stop(cycle_id)`/`kill_all()` → `killed` между шагами + journal; лимиты `max_tasks`/`max_hours`/`max_tasks_per_hour` → `limit_reached`; метрика `auto_loop_tasks_per_hour` (gauge core/obs + `/api/vibe/auto/metrics`); CRITICAL-шаг только со single-use token TTL 15 мин (семантика Capability Gateway R-018) — без валидного токена не выполняется, цикл в `awaiting_confirmation`, resume с token применяет и продолжает; kill -9 → resume продолжает цикл с последней контрольной точки), REST `api/routes_vibe.py` (`/api/vibe/auto/*`: read-only GET + POST start/stop/resume/kill под origin-guard SEC-01), UI «AUTO (R-064)» в `VibeTab.tsx` + типы `src/types/index.ts`, `data/vibe/auto/` (.gitignore + README), `docs/VIBE.md` §10, `tests/test_vibe_auto.py` (15, моки LLM); ROADMAP §7 R-064 → DONE; CHANGELOG append (CRLF); version НЕ повышена (релиз v3.19.20 — после merge lane9–lane13) |
| RELEASE-3.19.20 | 29.11.2026 | Wave 2 закрыта: R-162 (UPD-07), R-074/R-075, R-077/R-078, R-064 все DONE; аудит R-066..R-068 — отчёты в docs/AUDIT_*.md; PR #129–#133 (lane9–lane13) смержены; релиз v3.19.20; далее §8 фазы 1–5 по аудитам |
## Приложение A. Маппинг R-xxx → оригинальные ID → источник

| R-диапазон | Секция | Оригинальные ID | Источник |
|---|---|---|---|
| R-001..R-008 | §3.1 Updater/Git | UPD-01, UPD-02, UPD-03, UPD-04, UPD-05, UPD-06, GIT-01, GIT-UX-01 | docs/ROADMAP.md §3 + ROADMAP_mistral.md |
| R-009..R-013 | §3.2 PATCHMASTER/хранилища | PATCH-01, PATCH-02, PATCH-03, STORE-01, FILE-01 | docs/ROADMAP.md §4 + ROADMAP_mistral.md |
| R-014..R-017 | §3.3 Безопасность/плагины | SEC-01, SEC-02, PLUG-01, PLUG-02 | docs/ROADMAP.md §5 + ROADMAP_kimi.md |
| R-018..R-021 | §3.4 AI Engine | AI-01, AI-02, AI-03, AI-04 | docs/ROADMAP.md §6 |
| R-022..R-025 | §3.5 UI/OBS | UI-01, UI-02, OBS-01, OBS-02 | docs/ROADMAP.md §7 + ROADMAP_mistral.md |
| R-026..R-032 | §3.6 CI/OPS/DEP/DOC | CI-00, CI-01, CI-02, CI-03, OPS-01, DEP-01, DOC-01 | docs/ROADMAP.md §8 |
| R-033..R-037 | §4.1 Voice | VOICE-01..05 | ROADMAP_z.md §13.1–13.5 |
| R-038..R-041 | §4.2 Skills | SKILL-01..04 | ROADMAP_z.md §13.6–13.9 |
| R-042..R-045 | §4.3 MCP | MCP-01..04 | ROADMAP_z.md §13.10–13.13 |
| R-046..R-049 | §5.1 Screen | SCREEN-01..04 | ROADMAP_z.md §14.1–14.4 |
| R-050..R-053 | §5.2 Router | LLM-ROUTER-01..04 | ROADMAP_z.md §14.5–14.8 |
| R-054..R-056 | §5.3 Vibe | VIBE-01..03 | ROADMAP_z.md §14.9–14.11 |
| R-057..R-059 | §6 Agent | AGENT-01..03 | ROADMAP_z.md §15.1–15.3 |
| R-060..R-061 | §6 Sandbox | SANDBOX-01..02 | ROADMAP_z.md §15.4–15.5 |
| R-062..R-063 | §7 Marketplace | MKT-01..02 | ROADMAP_z.md §16.1–16.2 |
| R-064..R-065 | §7 Autonomous | AUTO-01..02 | ROADMAP_z.md §16.3–16.4 |
| R-066..R-068 | §8.1 Фаза 0 | LOC-01, SKILL-01, MCP-01 (legacy) | docs/ROADMAP.md §12 фаза 0 |
| R-069..R-073 | §8.2 Фаза 1 | LOC-02..06 | docs/ROADMAP.md §12 фаза 1 |
| R-074..R-079 | §8.3 Фаза 2 | SKILL-02..04, MCP-02..04 (legacy) | docs/ROADMAP.md §12 фаза 2 |
| R-080..R-084 | §8.4 Фаза 3 | VOICE-01..05 (legacy) | docs/ROADMAP.md §12 фаза 3 |
| R-085..R-089 | §8.5 Фаза 4 | SCR-01..05 | docs/ROADMAP.md §12 фаза 4 |
| R-090..R-094 | §8.6 Фаза 5 | VB-01..05 | docs/ROADMAP.md §12 фаза 5 |
| R-095..R-101 | §9.1 Горизонт A | LOCAL-01..05, LIM-01..02 | ROADMAP_kimi.md §12.1 |
| R-102..R-106 | §9.1 Горизонт B | SKILLS-01..03, MCP-01..02 (kimi) | ROADMAP_kimi.md §12.2 |
| R-107..R-110 | §9.1 Горизонт C | VOICE-01..04 (kimi) | ROADMAP_kimi.md §12.3 |
| R-111..R-113 | §9.1 Горизонт D | VIBE-01..03 (kimi) | ROADMAP_kimi.md §12.4 |
| R-114..R-116 | §9.1 Горизонт E | ECOS-01..03 | ROADMAP_kimi.md §12.5 |
| R-117..R-126 | §9.2 Домены | LOCAL, ROUTE, MEM, SKILL, MCP, VIBE, OBS, VOICE, DESK, AUTONOMY | ROADMAP_chatgpt.md §5 |
| R-127..R-136 | §9.2 Этапы | Этап 0..9 | ROADMAP_chatgpt.md §8 |
| R-137..R-146 | §9.2 Критерии готовности | 10 полей initiatives | ROADMAP_chatgpt.md §9 |
| R-147 | §9.2 Безопасность | READ/WRITE/CRITICAL + обязательные свойства | ROADMAP_chatgpt.md §7 |
| R-148..R-161 | §9.3 Этапы claude | Этап 1..14 + инженерные артефакты | ROADMAP_claude.txt |

Примечание: одноимённые оригинальные ID в разных источниках (например, VOICE-01 в z и в legacy §12, и в kimi) — это разные декомпозиции одной идеи; в маппинге они разведены по диапазонам.

## Приложение B. Источники

1. `docs/roadmap/ROADMAP_z.md` — umbrella Vision 4.x, ред. 3.0 (1359 стр.): фазы B–E, ADR-09..16, KPI §18, совместимость §19, DoD §20, журнал §21.
2. `docs/roadmap/ROADMAP_chatgpt.md` — принципы, 10 доменов, этапы 0–9, безопасность READ/WRITE/CRITICAL, критерии успеха, открытые вопросы (580 стр.).
3. `docs/roadmap/ROADMAP_claude.txt` — ASCII-архитектура, Backend ABC, VRAM-таблица, router YAML, Quota Ledger, Event Bus, этапы 1–14, первые 30 дней, открытые вопросы (243 стр.).
4. `docs/roadmap/ROADMAP_kimi.md` — горизонты A–E (LOCAL/LIM/SKILLS/MCP/VOICE/VIBE/ECOS), ADR-09..12 в своей редакции (74 стр.).
5. `docs/roadmap/ROADMAP_mistral.md` — копия плана ред. 1.6 + ADR-01..08 + PATCH-03..06, UPD-04/05, GIT-UX-01, OBS-02 (232 стр.).
6. `docs/ROADMAP.md` — операционный план, ред. 1.11: backlog Phase A §3–8, ADR-01..08 §9, DoD §10, долгосрочная карта фаз 0–5 §12 (333 стр.). Не изменён этим PR.
7. `docs/roadmap/HANDOFF.md` — признан устаревшим (актуальное — `docs/HANDOFF.md`), не участвует.

Конец документа. Append-only: новые записи — только вниз §13 и новые ID R-162+, существующие записи не переписываются (ADR-15).
