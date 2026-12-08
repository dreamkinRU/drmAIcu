# drmAIcu — консолидированный план развития (ROADMAP_CONSOLIDATED)

> **Редакция:** 1.1 · 30.11.2026 · **Базовая версия продукта:** 4.0.1 Vision (HEAD `5c9bf2f`, PR #195 + owner decisions v4.0.1) · **Собран из:** `docs/roadmap/ROADMAP_z.md`, `docs/roadmap/ROADMAP_chatgpt.md`, `docs/roadmap/ROADMAP_claude.txt`, `docs/roadmap/ROADMAP_kimi.md`, `docs/roadmap/ROADMAP_mistral.md` + `docs/ROADMAP.md` (редакция 1.11). `docs/roadmap/HANDOFF.md` признан устаревшим (актуальное — в `docs/HANDOFF.md`) и не участвует. `docs/ROADMAP.md` остаётся рабочим оперативным планом и этим PR не изменяется. Append-only: новые записи добавляются вниз, существующие не переписываются (ADR-15).

## 0. Как читать этот документ

- Задачи имеют сквозную нумерацию `R-001…R-161`; соответствие оригинальным ID источников — в [Приложении A](#приложение-a-маппинг-r-xxx--оригинальные-id).
- ADR-01…ADR-16 сохраняют свои номера и живут в [реестре](#2-adr-реестр-adr-01-16).
- **Статусы:** DONE / REVIEW / OPEN / AUDIT / DOING / BLOCKED / PROPOSED / DEFERRED. **Vision 4.x (Phase B–E + волны 5–8, §8–§9.2) ЗАВЕРШЁН на v4.0.0** (29.11.2026, PR #195, CI green 7/7); v4.0.1 (30.11.2026) — owner decisions (§12.3) + LINT-01 pyflakes-gate (PR #186). Открытый дальнейший план — **§9.4 (v4.1+, R-171..R-182)**.
- **Приоритеты:** P0 (риски данных/безопасности) / P1 (ядро) / P2 (поддержка/UX) / P3 (улучшения). При расхождении источников берётся наивысший.
- **Конфликты источников:** если 2+ источника согласны — берётся их формулировка; если большинства нет — все варианты приводятся дословно как альтернативы (см. §12).
- Фазы B–E даны без дат (статус PROPOSED); порядок фаз фиксирован, кварталы — ориентир, не обещание.
- **Выполненные фазы (A–E: R-001..R-064 + R-162) вынесены в [`docs/ROADMAP_ARCHIVE.md`](ROADMAP_ARCHIVE.md)** (ревью v3.19.21, R-166): здесь остался актуальный план — §8–§9, открытый R-065 и новые волны (§3.16). §13 (история релизов) — append-only, на месте.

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

**Статус на 30.11.2026 (v4.0.1 Vision):** целевое состояние Phase E достигнуто на v4.0.0 — локальный автономный голосовой агент на локальных моделях (целевые метрики WER/p95 TTS — R-177 в плане v4.1+), чтение экрана и файлов ПК (VLM local + OS automation), vibe-code цикл (router → patch → self-check → judge), переключение между моделями по capability+quota+VRAM, долговременная память, CRITICAL только через confirmation UI, работа в OS-sandbox, regression-тесты зелёные (1534 passed, 3 skipped из 1537). Дальнейшее развитие — §9.4.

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
| ADR-09 | Local-first routing: локальная модель по умолчанию; cloud — только fallback (quota 429, ADR-12) или явный opt-in пользователя (allow_cloud) с видимой пометкой в UI/логах | ACCEPTED (lane17 LOCAL-CORE, issue #137, R-070); реализация — core/providers_profile.py + agent_engine.py + core/router/matrix.py |
| ADR-10 | MCP bidirectional: внешние MCP-servers как плагины + Capability Gateway как MCP-server для внешних IDE | PROPOSED; требуется MCP-01..04 в Phase B |
| ADR-11 | Markdown-first skills над Plugin System v1.2: `data/skills/<name>/skill.md` + `tool.schema.json`; Python-плагины остаются low-level | PROPOSED; не отменяет ADR-07 (marketplace вне v1.0) |
| ADR-12 | Capability-aware vibe router: выбор по capability + quota + cost + VRAM + success-rate; local-first; переключение внутри local — только по cloud quota 429 (решение владельца 28.11.2026) | PROPOSED; LLM-ROUTER-01..04 в Phase C |
| ADR-13 | OS automation + local VLM для Computer Use: pyautogui/pyperclip/win32api/xdotool под локальным LLM + Qwen2-VL (или LLaVA-NeXT) для визуальной валидации перед CRITICAL; cloud CUA — опциональный fallback | PROPOSED; SCREEN-01..04 в Phase C |
| ADR-14 | Hybrid local ASR: faster-whisper medium для потока (low-latency, low-VRAM) + large-v3 для финальной транскрипции сложных запросов + cloud fallback (Groq Whisper) при overload | PROPOSED; VOICE-01 в Phase B |
| ADR-15 | Append-only ROADMAP: новые редакции добавляют разделы и ID, не переписывая существующие; документ растёт, navigation index обязателен в шапке | PROPOSED; применяется с редакции 3.0 |
| ADR-16 | Cloud quota tracking & failover chain: трекинг дневных/недельных лимитов free-tier по провайдерам (Groq/OpenRouter/Together/HF/Gemini free) с auto-refresh; цепочка local → cloud free → cloud paid | PROPOSED; LLM-ROUTER-02/03 в Phase C |
| ADR-17 | Conflict resolution при merge PR: авто для C0/C1 (rebase + гейты), владелец для C2 (одна сущность, разная семантика); ручной резолв — окно в стиле GitHub с выбором варианта hunks и коммита; источник решений — ADR/journal/CHANGELOG; см. `docs/ADR/17-conflict-resolution.md` | PROPOSED; триггер — PR #358 vs #366 (UpdateMasterPanel.tsx) |

### 2.2. Детализация ADR-09..16 (поля: решение / обоснование / риски / mitigation / статус)

- **ADR-09 Local-first routing. ACCEPTED (lane17, issue #137, R-070):** local-first жёстко (engine `_get_candidates` — локальные первые, cloud только при `allow_cloud=true`; matrix `lookup` поддерживает `allow_cloud: false`; пометка `[ADR-09]` в логах и бейдж в ProvidersTab). Обоснование: суверенитет запросов пользователя, cost control, offline capability. Риски: capability gap для задач уровня GPT-4, latency на слабом железе. Mitigation: VIBE-02 multi-model orchestration для сложных задач, LLM-ROUTER-03 failover при нехватке локальных ресурсов.
- **ADR-10 MCP bidirectional.** Обоснование: экосистема MCP быстро растёт, reuse готовых tools (filesystem, playwright, git), интеграция с IDE расширяет аудиторию. Риски: auth bridging, синхронизация permissions, malicious MCP-server. Mitigation: MCP-04 auth & permission bridging, SANDBOX-01/02 для сторонних MCP-servers, default CRITICAL для всех MCP tools.
- **ADR-11 Markdown-first skills.** Обоснование: `.md` пишется быстрее кода, пользователь без Python может создавать skills, LLM читает markdown лучше кода. Риски: меньше мощности, чем у Python; markdown injection; schema mismatch. Mitigation: skills вызывают capabilities только через существующий Capability Gateway (не прямой код), schema validation при load, SANDBOX для сторонних skills.
- **ADR-12 Capability-aware vibe router.** Trigger переключения: только cloud quota 429. Внутри local переключения НЕ автоматические. Обоснование: оптимальный выбор модели под задачу, предсказуемое использование quota, контроль cost. Риски: latency роутинга, maintenance матрицы, staleness. Mitigation: LLM-ROUTER-01 матрица с auto-update, lookup ≤ 5 ms.
- **ADR-13 OS automation + local VLM.** Обоснование: гибкая автоматизация + визуальная валидация перед CRITICAL = безопасность; полная локальность по умолчанию. Риски: VRAM cost VLM, OCR accuracy на русском, wrong coordinates → wrong actions. Mitigation: SCREEN-04 validation gate (VLM pre-check перед CRITICAL), SCREEN-02 OCR для текста, SCREEN-01 screenshot cache.
- **ADR-14 Hybrid local ASR.** Обоснование: low latency в live-режиме + high accuracy для финала + полная локальность. Риски: VRAM contention с LLM, русский WER на терминах, privacy cloud fallback. Mitigation: ASR backend eviction (LRU при VRAM ≥ 85%), custom vocabulary injection, явное согласие пользователя для cloud fallback.
- **ADR-15 Append-only ROADMAP.** Обоснование: сохранение истории решений предыдущих агентов, audit trail, предсказуемость для новых агентов. Риски: документ растёт бесконечно, устаревшие разделы вводят в заблуждение. Mitigation: navigation index в шапке, устаревшие разделы помечаются «(legacy)»/«(deprecated)», но не удаляются; DOC-01 hygiene.
- **ADR-16 Cloud quota tracking & failover.** Решение: трекинг дневных/недельных лимитов free-tier по провайдерам (Groq 30k tok/h + 14.4k req/day, OpenRouter, Together, HF, Gemini) с auto-refresh из rate-limit headers; цепочка local → cloud free → cloud paid. Риски: лимиты меняются, tracking accuracy, cost runaway на paid. Mitigation: LLM-ROUTER-02 quota tracker, daily cost cap, НЕТ silent fallback на paid (только opt-in).

## 3. Phase A — операционный backlog — R-001..R-032, R-162 — ЗАВЕРШЕНА (архив)

> Архив: см. `docs/ROADMAP_ARCHIVE.md` (соотв. раздел фаз).

## 4. Phase B — Voice + Skills + MCP Foundation — R-033..R-045 — ЗАВЕРШЕНА (архив)

> Архив: см. `docs/ROADMAP_ARCHIVE.md` (соотв. раздел фаз).

## 5. Phase C — Computer Use + Vibe Coding Router — R-046..R-056 — ЗАВЕРШЕНА (архив)

> Архив: см. `docs/ROADMAP_ARCHIVE.md` (соотв. раздел фаз).

## 6. Phase D — Multi-Agent + OS Sandbox — R-057..R-061 — ЗАВЕРШЕНА (архив)

> Архив: см. `docs/ROADMAP_ARCHIVE.md` (соотв. раздел фаз).

## 7. Phase E — Marketplace + Autonomous Loop — R-062..R-065

> Архив: см. `docs/ROADMAP_ARCHIVE.md` (соотв. раздел фаз).

## 8. Долгосрочная карта версий (фазы 0–5 из legacy ROADMAP.md §12) — R-066..R-094 (PROPOSED, без дат)

> Архив: см. `docs/ROADMAP_ARCHIVE.md` (соотв. раздел фаз).

## 9. Альтернативные декомпозиции (другие архитекторы) — R-095..R-161 (triage v3.19.27: PLANNED волна 6 / BACKLOG / COVERED; §9.3 вынесена в ROADMAP_ARCHIVE.md)

Эти три источника предлагают иную нарезку того же Vision 4.x. Они сохранены как альтернативы: при планировании конкретной итерации выбирается одна декомпозиция (основная — §4–§8), остальные — референсы. Конфликты с большинством зафиксированы в §12.

### 9.1 Горизонты A–E (источник: ROADMAP_kimi.md) — R-095..R-116

> Архив: см. `docs/ROADMAP_ARCHIVE.md` §9.

### 9.2 Домены, этапы и безопасность (источник: ROADMAP_chatgpt.md) — R-117..R-147

> Архив: см. `docs/ROADMAP_ARCHIVE.md` §9.

### 9.4 Дальнейший план v4.1+ (30.11.2026) — по важности (P0..P3) и скорости внедрения

База: остаток R-148..R-161 (`docs/ROADMAP_ARCHIVE.md` §9.3, PRIORITIZED) + закрытые owner-вопросы §12.3/§12.4/§12.5. Новые ID — R-171..R-182 (append-only, ADR-15). Скорость: «быстро» ≈ 1 lane (1 PR), «средне» ≈ 2–3 lane, «долго» = фаза (несколько волн).

| R-ID | Направление (закрывает из §9.3) | Суть | Приоритет | Скорость | Зависимости |
|---|---|---|---|---|---|
| R-181 | SKILL-ECOSYSTEM (этапы 7–8, R-154/R-155) | Marketplace v2: подпись skill-пакетов (ADR-07), install/update/rollback, витрина; без автопубликации | P2 | долго | R-062/R-063 DONE, ADR-07 |
| R-182 | EDGE-REMOTE (R-065, AUTO-02) | Остаётся DEFERRED по ADR-08 (безопасность remote-режима); revisit после review Phase E — не начинать раньше R-171..R-180 | P3 | долго | ADR-08 |
| R-183 | CLOUD-QUOTA-FAILOVER (ADR-16) | Трекинг дневных/недельных free-tier лимитов облачных провайдеров (Groq/OpenRouter/Together/HF/Gemini) с auto-refresh из rate-limit headers; failover-цепочка local → cloud free → cloud paid поверх R-091/R-171; daily cost cap; НЕТ silent fallback на paid (только opt-in); backend-only, без UI | P2 | средне | ADR-16 PROPOSED; OPEN — issue #231, волна 10 |

> **DONE (волна 9, 30.11.2026): R-171..R-180 закрыты (PR #207..#218) — строки вынесены в архив: `docs/ROADMAP_ARCHIVE.md` §9.4 (архив).**

**Рекомендуемый порядок внедрения:** сначала «быстро + P1» — R-171, R-172, R-175 (и «быстро + P2» R-179, R-180) одной волной (~5 lane, 1 PR на lane); затем «средне» — R-173, R-174, R-176, R-177, R-178 (волны 2–3); далее «долго» — R-181 (v4.2), R-182 (DEFERRED).
- **Волна 9 (запущена 30.11.2026):** issue #197..#206 → lane48..lane57 (PR #207..#218); **R-171..R-180 ВСЕ DONE (волна 9 закрыта)** — lane50 PR #208 (`8374f3c`), lane49 PR #210 (`3fe03c2`), lane48 PR #218 (`2763ca9`), lane52 PR #207 (`a875f2e`), lane51 PR #213 (`8a0d83b`), lane54 PR #212 (`53979ac`), lane53 PR #216 (`93e6bfa`), lane55 PR #217 (`aeff29a`), lane56 PR #211 (`45536c3`), lane57 PR #215 (`021c314`).

### 9.5 Статус на 01.12.2026 (v4.1.13) — снимок: сделано / в работе / осталось

**Сделано (DONE):**
- Phase A–E (R-001..R-065 + R-162) — завершены на v4.0.0 (29.11.2026, PR #195, CI green); детальный план — в `docs/ROADMAP_ARCHIVE.md` §8–§9.
- Волна 9 (30.11.2026): **R-171..R-180 все DONE** (PR #207..#218) — quota ledger, router-профили, task-bench, e2e-regression, doc-drift gate, screen-стабильность, voice-quality bench, memory-persona, obs-dashboard, reaudit-gate.
- Релизы v4.1.0–v4.1.13 (30.11–01.12.2026, PR #207–#261): UI shell (MicBadge/privacy, sync-дуга, footer-метрики), автопроверка версий с throttled ls-remote/fetch, список/merge PR из UI, системный mute микрофона (PnP все устройства + HKCU ConsentStore, UAC-hint), UAC-takeover/restart-elevated hardening (takeover.lock, stale-flag cleanup, uac_timeout/uac_cancelled), merge_gate v3 + OTP, очистка GitHub-организации — см. `docs/CHANGELOG.md` §v4.1.x и §13 выше.
- Тесты: full suite **1699 passed / 1 skipped** (зафиксировано на v4.1.3; далее прирост в v4.1.4–v4.1.13), CI green (pytest Ubuntu+Windows, typecheck/build/test:frontend).

**В работе (DOING):**
- **R-181 SKILL-ECOSYSTEM (Marketplace v2)** — волна 10, issue #232, lane58, draft PR `vibe/lane58-r181-mkt-v2-a233a2`: `verify_installed`/`rollback_pack`/install через single-use review_token + витрина `marketplace.html`; в main пока не вмержено (ветка, не релиз).

**Осталось / не реализовано (OPEN):**
- **R-183 CLOUD-QUOTA-FAILOVER (ADR-16, issue #231, волна 10, P2)** — единый трекинг day/week лимитов free-tier облачных провайдеров (Groq/OpenRouter/Together/HF/Gemini) с auto-refresh из rate-limit headers, daily cost cap и failover-цепочкой local → cloud free → cloud paid (только opt-in, без silent paid-fallback), backend-only. Частично перекрыто R-171 (quota ledger) и R-052/R-053 (failover chain), но cloud-специфичный лимит-трекинг и cost cap пока НЕ реализованы.
- Открытые owner-вопросы §12.4 (5 рекомендаций chatgpt §13, не утверждённых).

**DEFERRED (не планируем сейчас):**
- **R-182 EDGE-REMOTE / ADR-08** — remote-режим и большой rewrite: DEFERRED, revisit после review Phase E.
- **ADR-06** GitHub App / PR-Issues manager — DEFERRED (не будет новой инициативы).
- **ADR-07** автопубликация в marketplace — вне v1.0, отдельное owner-решение.
- Legacy-фазы §8.1–8.7 (LOC/SKILL/MCP/voice/PC-actions/vibe/матрицы, статусы PROPOSED без дат) — по факту перекрыты реализацией фаз A–E и волны 9 (`core/providers_profile.py`, `core/skills/`, `core/mcp/`, `core/voice/`, `core/screen/`, `core/router/`, `core/memory/`); поддерживаются как исторический источник, новых работ по ним нет.

### 9.6 Статус на 03.12.2026 (v4.1.16, PR #284/#285) — снимок: сделано / в работе / осталось

**Сделано (DONE):**
- **PR #284** — диагностика микрофона в UI: тултип MicBadge (admin да/нет/? + последний code), панель «Микрофон — диагностика API» во вкладке Логи (последний полный ответ `POST /api/system/mic-mute`: code/partial/reboot_required/device_disabled/pnp_error/devices); DomainStatusPanel (Auto/MCP/Screen/Voice) — свернуты в кнопку «Служебные данные».
- **PR #285** — merge PR в мастере сразу пересобирает фронтенд (`npm run build` → dist hot-swap, UI без рестарта); в ответе `frontend_rebuilt`/`frontend_fingerprint`/`restart_required`; падение сборки не ронет merge.
- **CI windows-only** — `.github/workflows/ci.yml`: все джобы на windows-latest (engine 10 шардов, integration, e2e-regression, frontend, change-scope); ubuntu-раннеры отключены; гейт-тесты `test_docs_hygiene.py`/`test_ci_gate.py` обновлены.

**В работе (DOING):**
- **R-181 SKILL-ECOSYSTEM (Marketplace v2)** — волна 10, issue #232, lane58, draft PR `vibe/lane58-r181-mkt-v2-a233a2` (без изменений в относи в main).

**Осталось / не реализовано (OPEN):**
- **R-183 CLOUD-QUOTA-FAILOVER (ADR-16, issue #231, волна 10, P2)** — без изменений со става §9.5.
- Открытые owner-вопросы §12.4 (5 шт.).
- **Новое (владелец, 03.12.2026):** покомпонентный аудит панели по каждой вкладке + подробное руководство пользователю (раздел USER_GUIDE по вкладкам) — следующишая задача после v4.1.16.

**DEFERRED (не планируем сейчас):** R-182 EDGE-REMOTE / ADR-08; ADR-06 (GitHub App); ADR-07 autopublish marketplace; legacy-фазы §8.1–8.7 — см. §9.5.

### 9.7 Статус на 08.12.2026 (v5.0.0 released + волна 11) — append-only, §9.5/§9.6 не меняем

**Сделано (DONE):**
- **v5.0.0 released** (Stage 7 cutover): PR #411/#412/#413 merged, version.py → 5.0.0, RELEASE-5.0.0 в журнале.
- **R-181 SKILL-ECOSYSTEM (issue #232) — DONE фактически**: код в main (`core/skills/marketplace.py`: verify_installed/rollback_pack/preview_install/review_token, `api/routes_skills_marketplace.py`, e2e-сценарии 11–13). Close-out записан как R-184 (волна 11).
- **R-183 CLOUD-QUOTA-FAILOVER (issue #231) — DONE фактически**: `core/router/quota.py` (free-tier лимиты, auto-refresh из rate-limit headers, daily cost cap, fail-closed consume), quota-ledger hard-stop, failover-цепочка local → cloud free (paid только opt-in, без silent fallback); тесты `test_r183_cloud_quota_failover.py`. Close-out — R-184.
- **R-185 (волна 11, новая)**: `POST /api/agents/cancel` — внешняя отмена активного run через `last_run_context` (origin-guard + single-use token); тесты 4 passed.

**Осталось / не реализовано (OPEN):** owner-вопросы §12.4 (5 шт.).

**DEFERRED:** R-182 EDGE-REMOTE / ADR-08; ADR-06; ADR-07 autopublish; legacy §8.1–8.7.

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
- **Решение владельца (01.12.2026, issue #230):** п.5 — выбран вариант (a) allowlist: cloud-доступ по умолчанию ТОЛЬКО к провайдерам без обучения на данных (no-training/zero-retention); allowlist фиксируется в конфиге `data/router/providers.json` (поле `no_training` у cloud-провайдеров: `groq`/`together`/`huggingface`/`gemini` = true, `openrouter` = false — маршрутизирует на сторонние upstream); расширение allowlist — только явным решением владельца (append-only запись в этом разделе); полный запрет cloud для кодов/документов НЕ вводится — уже покрыт `privacy_mode` (R-099) + opt-in `allow_cloud` (ADR-09); блокер для R-183 (issue #231) снят. Без кода.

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
- R-073 (LOC-06): встроенный llama.cpp — DEFERRED до доказательства потребности реестром R-072. Обновлено 30.11.2026 (решение владельца): делаем — внешний llama-server (lane32, R-073) + embedded-проба llama-cpp-python (`embedded_available`), видимость в /api/providers/availability.

## 13. История релизов и волн (журнал, append-only)

> **CUTOVER (P4):** журнал переехал в `data/roadmap/journal.jsonl` (runtime, не коммитится) с рендером в `docs/ROADMAP_JOURNAL.md`. Эта секция **заморожена**: новые записи append-ятся только в `journal.jsonl`, когда `data/roadmap/config.json` = `{"journal_source": "jsonl", "shadow": false}`. См. `data/roadmap/README.md` (P4), `scripts/migrate_sec13_to_journal.py` (миграция §13 → jsonl) и `scripts/render_roadmap_journal.py` (рендер).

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
| R-147 | §9.2 Безопасность | READ/WRITE/CRITICAL + обязательные свойства | PLANNED — волна 7 (triage v3.19.29, решение владельца) |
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
| RELEASE-4.1.12 | 01.12.2026 | Релиз v4.1.12: PR #248 (MIC-UNMUTE-ROBUST), PR #249 (UI-VERSION-LABELS-FOOTER-FIXED), PR #243 (TAKEOVER-ORPHAN-REAP) — version.py/package.json/package-lock.json → 4.1.12; бейджи 5 доков → 4.1.12 (R-175); CHANGELOG §v4.1.12 (CRLF) |

## 13.6 Принятые правила процессов запуска (06.12.2026, владелец: dreamkinRU)

Полный свод — `docs/LAUNCHER_RULES.md`. Кратко: порты 8080 (backend) / 5173 (UI), pre-bind портов (#350); автопересборка dist при старте/рестарте если stale (#339/#342), в prod watcher не держим, в dev — chokidar+debounce; метрика старта = оба порта ready; пульт процессов/таймеров в UI (футер + мастер); все интервалы в Настройки → Таймеры; изменения только через PR, история в CHANGELOG.md.

## 13.7 Исполняемые гейты из скиллов (06.12.2026, владелец: dreamkinRU)

- `scripts/skill_gate.py` (stdlib-only) исполняет `gate:` из frontmatter `data/skills/*/skill.md` над diff `origin/main...HEAD`: fail-closed `GATE FAIL ...` + exit 1, JSON-отчёт. Гейты: ui-contracts (i18n-only/testid-on-interactive/version-sync, scope `src/**/*.tsx`), repo-status (branch-not-main/clean-worktree/no-divergence), images-inline (md-app-served-images). Allowlist legacy: `data/skills/<name>/gate-allowlist.txt`. Валидация gate при load fail-closed (`validate_gate` в `core/skills/models.py`). pre-push opt-in (`.githooks/`, `core.hooksPath`), CI-шаг в job `engine` + артефакт. Тесты `tests/test_skill_gate.py` (tmp-git-репо, 11 passed). Документация: `docs/SKILLS.md` §9, `docs/USER_GUIDE.md`.

## План будущего major-релиза 6.0 — Visual lane (08.12.2026)

Решения владельца по визуальной архитектуре: [Visual Architecture 6.0](VISUAL_ARCHITECTURE_6.0.md). Реализация OPEN; текущий релиз 5.0.0 не меняется. Product Manager координирует приоритеты, распределение задач внешним агентам, зависимости и критерии приёмки. Visual lane ограничена UI/UX; системные изменения передаются соответствующим владельцам. Инструкции: [Visual AGENTS.md](../packages/visual/AGENTS.md). Глобальные R-ID назначает PM; локальные V6-VIS-01..08 описаны в спецификации. AI/LLM редактора и drmAgentVisial — вне текущей реализации.
