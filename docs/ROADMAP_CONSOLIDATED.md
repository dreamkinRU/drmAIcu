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

Статус: 31 DONE + R-006 REVERTED (v3.19.12, PR #79) + R-162 (UPD-07) DONE (v3.19.20) + R-170 (UPD-08) DONE (v3.19.25).
Все задачи с деталями — в `docs/ROADMAP_ARCHIVE.md` (§3, включая `### 3.1`–`### 3.12`).

| Диапазон | Всего | DONE | Примечание |
|---|---|---|---|
| R-001..R-032 | 32 | 31 | R-006 REVERTED по решению владельца |
| R-162 (UPD-07, §3.12) | 1 | 1 | v3.19.20, PR #130 |

### 3.13 UX wave 2 (v3.19.21) — R-163..R-167

| R-ID | Orig | Задача | P | Статус | Примечание |
|---|---|---|---|---|---|
| R-163 | MD-UX-01 | MD-таб: список документов слева + просмотр справа, дефолт README.md, рабочий размер шрифта (A−/A+ + select, inline на .prose), подсказки | P2 | DONE | v3.19.21, `src/components/tabs/MDTab.tsx` |
| R-164 | SCR-TS-01 | Troubleshoot: кнопка «Решить проблему» для отсутствующих backend'ов захвата (mss/PIL/pyautogui) | P2 | DONE | v3.19.21, `POST /api/screen/fix-backends` (pip install в текущий env + re-probe), кнопка в ScreenTab |
| R-165 | FILE-CLN-02 | Файлы: интеллектуальный режим очистки v2 — скан runtime-зон (__pycache__, *.tmp, data/**), safe-delete → project_archive/cleanup-<stamp>/ (восстановимо), review для спорного | P1 | DONE | v3.19.21, `POST /api/project/cleanup-v2/{scan,apply}` |
| R-166 | DOC-02 | Review документации: вынос выполненного в `docs/ROADMAP_ARCHIVE.md`, обновление HANDOFF/ARCHITECTURE/USER_GUIDE | P2 | DONE | v3.19.21 |
| R-167 | UI-PROP-01 | Proposal редизайна интерфейса изображениями (3 варианта) | P3 | DONE | v3.19.21, `docs/UI_PROPOSALS.md` + `docs/ui-proposals/*.svg` |

### 3.14 Docs UI (v3.19.23) — R-168

|---|---|---|---|---|---|
| R-168 | DOC-03 | MD-таб: динамический список всех *.md (корень + docs/) через `GET /api/docs/list` (title из первого `# `, описание из первой непустой строки, README.md первым, fallback на статичный `mdFiles`); `docs/ROADMAP.md` — deprecated в UI; ссылки в HANDOFF/README/ARCHITECTURE/OPERATIONS на старый ROADMAP.md → ROADMAP_CONSOLIDATED.md (+ ROADMAP_ARCHIVE.md) | P2 | DONE | v3.19.23, `api/routes_system.py`, `src/services/api.ts`, `src/components/tabs/MDTab.tsx`, `src/utils/constants.ts`, `tests/test_docs_list.py` |

### 3.15 Docs UI fix (v3.19.24) — R-169

|---|---|---|---|---|---|
| R-169 | DOC-04 | MD-таб: вернуть короткое описание на кнопках (имя файла + описание как было); кураторские описания для всех документов (`_MD_LIST_DESC`), важные первыми (`_MD_LIST_FEATURED`: README, ROADMAP_CONSOLIDATED, ROADMAP_ARCHIVE, HANDOFF, ARCHITECTURE, USER_GUIDE, CHANGELOG, NEW_FEATURES), аудиты `docs/AUDIT_*` — в конец списка | P2 | DONE | v3.19.24, `api/routes_system.py` (`/api/docs/list`), `src/components/tabs/MDTab.tsx` |

### 3.16 Updater UI fix (v3.19.25) — R-170

|---|---|---|---|---|---|
| R-170 | UPD-08 | Мастер обновлений: при CHECKED + behind=0 (входящих нет, «Входящая синхронизация») шаг 2 больше не зависает на «Выполняется…» — шаги 2/3 pending (`updateSteps(state, nothingToApply)` в `src/components/tabs/updatePresentation.ts`, `useUpdateWizard.ts`) | P2 | DONE | v3.19.25, `tests/update_presentation.test.mjs` |

### 3.17 Roadmap triage (v3.19.27) — решения владельца

| Пункт | Решение (1-делаем/2-позже/3-бэклог/4-не делаем) | Куда |
|---|---|---|
| R-082 intent-слой, R-084 диалог/barge-in/wake word, R-092 vibe-loop self-check | 1) точно делаем | **волна 5** (lane24–26) |
| R-073 llama.cpp-провайдер; R-107/108/109 офлайн-голос; R-095 model manager; R-097/098 бенчмарки+VRAM; R-099/113/115 приватность/RAG; R-134/135/136 UX | 1) точно делаем | **волна 6** (R-099 и R-136 — первыми) |
| R-065 AUTO-02 | 2) позже | остаётся DEFERRED (ADR-08) |
| R-111/122/123 агентность, R-117..R-147 остатки §9.2, R-127..R-133 операционка | 2) позже | BACKLOG после волны 5 |
| §9 уже покрытые: R-100/101/102/103/104/105/106/110/112/114/116 | закрыты | COVERED by R-xxx в статусах §9 |
| §9.3 календарь R-148..R-161 | убрано из плана | вынесено в `docs/ROADMAP_ARCHIVE.md` |

## 4. Phase B — Voice + Skills + MCP Foundation — R-033..R-045 — ЗАВЕРШЕНА (архив)

Все 13 задач DONE (v3.19.16, PR #103–#105, lane3). Детали — `docs/ROADMAP_ARCHIVE.md` (§4).

## 5. Phase C — Computer Use + Vibe Coding Router — R-046..R-056 — ЗАВЕРШЕНА (архив)

Все 11 задач DONE (v3.19.18, PR #111–#115, lane4). Детали — `docs/ROADMAP_ARCHIVE.md` (§5).

## 6. Phase D — Multi-Agent + OS Sandbox — R-057..R-061 — ЗАВЕРШЕНА (архив)

Все 5 задач DONE (v3.19.19, PR #120–#123, lane5–lane7). Детали — `docs/ROADMAP_ARCHIVE.md` (§6).

## 7. Phase E — Marketplace + Autonomous Loop — R-062..R-065

R-062/R-063 DONE (v3.19.19, lane8 MKT, PR #120), R-064 DONE (v3.19.20, lane9 AUTO, PR #131) — детали в `docs/ROADMAP_ARCHIVE.md` (§7).
Осталось: R-065 — DEFERRED ниже.

#### R-065 · AUTO-02 — Edge deployment & remote agent mode — DEFERRED per ADR-08
- **Суть:** удалённый режим агента / edge-деплой — отложено: сначала доказать ценность и безопасность локального автономного режима (ADR-08: никаких больших rewrite, миграций БД, удалённого доступа).
- **Поля:** статус: DEFERRED; revisit после Phase E review.

## 8. Долгосрочная карта версий (фазы 0–5 из legacy ROADMAP.md §12) — R-066..R-094 (PROPOSED, без дат)

Источник: `docs/ROADMAP.md` §12 (ред. 1.7+). Это альтернативная «вертикальная» декомпозиция Vision 4.x по версиям; она Дополняет фазы B–E из §4–§7 (горизонтальная), а не заменяет их. Матрица версий в конце.

### 8.1 Фаза 0 — аудит и фундамент (первый инкремент разделения)

|---|---|---|---|---|
| R-066 | LOC-01 | Инвентаризация провайдерного слоя: фактическая матрица провайдеров (транспорт, health, streaming, модели, контекстные лимиты, таймауты, 429/401 → живой статус) | P1 | DONE (аудит v3.19.20, отчёт docs/AUDIT_*.md; реализация v3.19.22) |
| R-067 | SKILL-01 | Аудит Capability Gateway и Plugin-контрактов под скиллы: схема capability, классификация доступа, single-use токены, журнал | P1 | DONE (аудит v3.19.20, отчёт docs/AUDIT_*.md; реализация v3.19.22) |
| R-068 | MCP-01 | Исследование MCP: транспорт (stdio первым), модель угроз, как MCP tools → capabilities с обязательной классификацией READ/WRITE/CRITICAL | P2 | DONE (аудит v3.19.20, отчёт docs/AUDIT_*.md; реализация v3.19.22) |

### 8.2 Фаза 1 — локальное ядро local-first (ориентир v3.20.x–3.24.x)

|---|---|---|---|---|
| R-069 | LOC-02 | Единый профиль локального провайдера (Ollama/LM Studio/BIONIC/STRATA): capabilities, контекстные лимиты, TTFT-метрики, health, деградации в UI; следует unification-план AI-02 | P1 | DONE (lane17 LOCAL-CORE, issue #137) |
| R-070 | LOC-03 | Политика «локально по умолчанию»: маршрутизация по умолчанию на локальную модель; облачный провайдер — только явный opt-in | P1 | DONE (lane17 LOCAL-CORE, issue #137; ADR-09 ACCEPTED) |
| R-071 | LOC-04 | VRAM/ресурсный менеджмент: профиль моделей, occupied VRAM, приоритеты между консолью/агентами/голосом/экром через ResourceGovernor; unsupported ≠ 0 (следует OBS-01) | P2 | DONE (lane17 LOCAL-CORE, issue #137) |
| R-072 | LOC-05 | Модельный реестр: размер, квант, последнее использование, назначение (chat/vision/STT/TTS/код); фундамент для фаз 3–4 | P2 | DONE (lane17 LOCAL-CORE, issue #137) |
| R-073 | LOC-06 | Опциональный встроенный llama.cpp-провайдер (gguf-загрузка, горячая смена) — только если реестр R-072 покажет потребность; не дублировать Ollama | P3 | DONE — lane32 (волна 6, issue #162 → PR, `vibe/lane32-llamacpp-r073-df2011`): `core/providers/llamacpp.py` + регистрация type=llamacpp (порт 8090) |

### 8.3 Фаза 2 — скиллы и MCP (ориентир v4.0–4.2)

|---|---|---|---|---|
| R-074 | SKILL-02 | Контракт скилла: ID, версия, класс доступа READ/WRITE/CRITICAL, schema-validated параметры; регистрация в Gateway как capability; скилл = переиспользование существующего механизма, не второе исполнение | P1 | DONE (lane12 SKILL2, issue #127) |
| R-075 | SKILL-03 | Файловые скиллы: чтение/поиск/организация файлов в границах FILE-01; WRITE — только с подтверждением; удаление/системные области = CRITICAL | P1 | DONE (lane12 SKILL2, issue #127) |
| R-076 | SKILL-04 | Импорт скилл-пакетов: не доверенный код — diff rev/validate, разрешения по умолчению, подпись/хеш в манифесте; injection-сценарии закрыты | P2 | DONE (lane14 SKILL-IMPORT, issue #134) |
| R-077 | MCP-02 | MCP-клиент stdio: подключение внешнего MCP-сервера как источника tools; tool → capability с обязательной классификацией; вывод MCP — не доверенные данные | P1 | DONE (lane13, issue #128) |
| R-078 | MCP-03 | MCP over HTTP/SSE: управление соединениями (launch/stop/health), изоляция секретов, redaction в логах (следует OBS-01) | P2 | DONE (lane13, issue #128) |
| R-079 | MCP-04 | drmAIcu как MCP-сервер: экспорт capabilities (диагностика, состояние обновлений, repos READ) внешним MCP-клиентам; только READ на первом этапе | P3 | DONE (lane15 MCP-SERVER, issue #135) |

### 8.4 Фаза 3 — голосовой канал (ориентир v4.3–4.6)

|---|---|---|---|---|
| R-080 | VOICE-01 | Выбор локального STT: русский язык, размер/квант модели, VRAM, задержка; кандидаты из реестра R-072 | P1 | DONE (lane16 VOICE, issue #136) |
| R-081 | VOICE-02 | Микрофонный канал: VAD, push-to-talk, постоянная индикация записи, полное локальное распознавание; аудио не покидает машину | P1 | DONE (lane16 VOICE, issue #136) |
| R-082 | VOICE-03 | Intent-слой: речь → структурированное намерение → вызов capability через Gateway; тот же путь, что и текстовый консольный запрос | P2 | DONE (lane24 VOICE-INTENT, issue #154) |
| R-083 | VOICE-04 | Локальный TTS-ответ: синтез речи локально, настройка голоса/скорости, отключаемый | P2 | DONE (lane16 VOICE, issue #136) |
| R-084 | VOICE-05 | Диалог и прерывания: контекст диалога, barge-in, wake word — только после стабильности R-081..R-083 | P2 | DONE (lane25 VOICE-DIALOG, issue #155) |

### 8.5 Фаза 4 — действия на экране и с файлами ПК (ориентир v4.6–4.9)

|---|---|---|---|---|
| R-085 | SCR-01 | Аудит UIA/pywinauto на Windows: какие приложения доступны через UI automation, какие нет; матрица «приложение → доступно» на реальной машине | P1 | DONE (lane18, issue #138) |
| R-086 | SCR-02 | Vision-контур: скриншот → локальная vision-модель → структурированное описание экрана (элементы, текст, состояние); постоянная индексация экрана | P1 | DONE (lane18, issue #138) |
| R-088 | SCR-04 | Guardrails: whitelist приложений, запрос илю injection в окно с повышенными правами, горячая клавиша немедленной остановки цепочки, полный журнал действий со скриншотами (следует OBS-01) | P2 | DONE (lane23 SCREEN-GUARD, issue #148) |
| R-089 | SCR-05 | Наблюдательный READ-режим: экран → контекст для диалоговых запросов («что у меня открыто»), только READ, появляется в UI явно | P2 | DONE (lane23 SCREEN-GUARD, issue #148) |
| R-087 | SCR-03 | Исполнитель действий: UIA-first, vision-fallback: клик/ввод текста/горячие клавиши; каждое действие = WRITE-подтверждение через AI-01; batch-цепочки не выполняются без подтверждений | P1 | DONE (lane22, issue #147) |

### 8.6 Фаза 5 — вайб-кодинг и роутинг лимитов (параллельно с фазами 2–4)

|---|---|---|---|---|
| R-090 | VB-01 | Аудит лимитов и ошибок провайдеров: где видны 429/401/квоты, как ведутся, фактическая матрица по провайдерам | P1 | DONE (lane19 QUOTA-AUDIT, issue #144) |
| R-091 | VB-02 | Политика переключения: автоматическая цепочка fallback — локальная модель → облачный ключ → следующая облачная; каждая смена модели видна в UI и журнале | P1 | DONE (lane20 FALLBACK-CHAIN, issue #145; ADR-09/ADR-12) |
| R-092 | VB-03 | Vibe-Loop: генерация патча → self-check (тесты по затронутой области) → судья → превью в PATCHMASTER → apply после подтверждения | P1 | DONE — lane26 (волна 5, issue #156 → PR, `vibe/lane26-vibe-selfcheck-r092-df2011`): `core/vibe/selfcheck.py` + REST `/api/vibe/selfcheck/*` + VibeTab |
| R-093 | VB-04 | Маршрутизация по типу задачи: «модель выбрана» и «код проверен тестами» — разные вещи; для code — отдельный контур (coder-модели из реестра) | P2 | DONE (lane21 ROUTER-TASK, issue #146) |
| R-094 | VB-05 | Наблюдаемость вайб-циклов: отдельные метрики (успех первой итерации, стоимость, задержки) поверх OBS-01 | P2 | DONE (lane21 ROUTER-TASK, issue #146) |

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

## 9. Альтернативные декомпозиции (другие архитекторы) — R-095..R-161 (triage v3.19.27: PLANNED волна 6 / BACKLOG / COVERED; §9.3 вынесена в ROADMAP_ARCHIVE.md)

Эти три источника предлагают иную нарезку того же Vision 4.x. Они сохранены как альтернативы: при планировании конкретной итерации выбирается одна декомпозиция (основная — §4–§8), остальные — референсы. Конфликты с большинством зафиксированы в §12.

### 9.1 Горизонты A–E (источник: ROADMAP_kimi.md) — R-095..R-116

Горизонт A — локальный фундамент (после AI-01, параллельно с P2-аудитами):

|---|---|---|---|---|
| R-095 | LOCAL-01 | Local Model Manager: скачивание/кеш/удаление локальных моделей (GGUF через huggingface_hub, встроенный backend llama.cpp рядом с Ollama/LM Studio/Strata/Bionic), прогресс, проверка хэшей, очередь, отмена, автовыгрузка embed-моделей как в существующем UI | P2 | DONE — lane28 (issue #158, draft PR `vibe/lane28-model-mgmt-r095-r097-r098-df2011`): core/models/manager.py + REST /api/models/manager/* + ModelsTab ManagerPanel; версия НЕ повышена |
| R-096 | LOCAL-02 | Единый Inference Router: local-first маршрутизация по профилям задач (code/chat/vision/fast/judge), глобальный no-cloud переключатель, политика «облако только с явной пометкой приватности», единый envelope для синхронных и SSE-путей | P1 | DONE — волна 7 (lane34, issue #176, `vibe/lane34-router-unified-r096-df2011`): kinds judge/fast, глобальный no-cloud toggle из settings, route() + envelope sse-v1, REST /api/router/route/default + /envelope, RouterTab чип |
| R-097 | LOCAL-03 | Реестр локальных моделей + бенчмарки: tok/s, TTFT, качество на детерминированных fixtures, рекомендации по квантованию и контексту с учётом VRAM, честные метрики «подходит/не подходит» | P2 | DONE — lane28 (issue #158, draft PR): core/models/bench.py + REST /api/models/bench* + ModelsTab BenchPanel; версия НЕ повышена |
| R-098 | LOCAL-04 | GPU/VRAM telemetry + offload-advisor: подбор n_gpu_layers, контекста и bata под свободную VRAM; источник — существующий мониторинг RAM/VRAM; unsupported ≠ 0 (следует OBS-01) | P2 | DONE — lane28 (issue #158, draft PR): core/models/vram_advisor.py + REST /api/models/advisor/* + ModelsTab AdvisorPanel; версия НЕ повышена |
| R-099 | LOCAL-05 | Приватный режим: глобальный запрос «не уходить наружу», redaction секретов перед любым внешним вызовом (следует SEC-01), журнал «что ушло в облако» с временем, провайдером и промптом | P1 | DONE — lane29 PRIVACY (issue #159, ветка `vibe/lane29-privacy-r099-df2011`, draft PR), волна 6 |
| R-100 | LIM-01 | Quota Tracker: учёт daily/weekly лимитов облачных провайдеров, значения задаёт владелец вручную + автовосстановление по HTTP 429 и заголовкам ответа; диск остатков в UI; никакого hardcode квот, free-tier условия меняются | P2 | COVERED by R-090 (v3.19.26, quota-аудит) |
| R-101 | LIM-02 | Circuit breaker и fallback-цепочки: порядок local → cloud-A → cloud-B → local-small, автоматический возврат на local-first после восстановления, видимый журнал переключений и причин | P2 | COVERED by R-091 (v3.19.26, fallback-цепочка) |

Горизонт B — скиллы и MCP («руки и глаза агента»):

|---|---|---|---|---|
| R-102 | SKILLS-01 | Система скиллов: каталог декларативных скиллов, манифест = заявка на capabilities (формат `<service>.<resource>.<action>`) + JSON-схема параметров + описание; исполнение только через Capability Gateway; регистрация и исполнение tools только через Gateway; песочница путей как в B9 (следует AI-01, не дублирует его) | P1 | COVERED by R-074/R-075 (v3.19.20, скиллы) |
| R-103 | SKILLS-02 | Desktop Skills (Windows): скриншоты, OCR локальной моделью, перечисление окон, UIA-автоматизация (клики/ввод) с allowlist целевых приложений; чтение/запись буфера обмена как READ/WRITE-capabilities; каждое действие на экране — подтверждаемое capability | P2 | COVERED by R-085..R-089 (v3.19.22/26, screen) |
| R-104 | SKILLS-03 | File Skills: чтение, поиск, сравнение и организация файлов проекта и пользовательских папок в границах guards.py-песочницы; никакого произвольного shell — только allowlist-операции как capabilities; symlink/reparse отклоняются | P1 | COVERED by R-075 (v3.19.20, file skills) |
| R-105 | MCP-01 | drmAIcu как MCP-server: внешние IDE получают доступ к диагностике, состоянию обновлений, repos READ; только READ на первом этапе | P2 | COVERED by R-079 (v3.19.22, MCP-server) |
| R-106 | MCP-02 | MCP-клиент: подключение внешних MCP-servers (fs, screen, browser, git), mapping tools → capabilities с классификацией доступа | P2 | COVERED by R-077/R-078 (v3.19.20, MCP-клиент) |

Горизонт C — голос:

|---|---|---|---|---|
| R-107 | VOICE-01 | Локальный ASR: faster-whisper (или аналог) локально, выбор модели/языка, VRAM-учёт | P2 | DONE — волна 5 (lane27, issue #157, draft PR `vibe/lane27-offline-voice-r107-r108-df2011`) |
| R-108 | VOICE-02 | Локальный TTS: Piper (или аналог) для голосовых ответов агента, выбор голоса, регулировка скорости, офлайн | P3 | DONE — волна 5 (lane27, issue #157, draft PR `vibe/lane27-offline-voice-r107-r108-df2011`) |
| R-109 | VOICE-03 | Активация: push-to-talk в панели как обязательный минимум v1; wake-word (openWakeWord или аналог) — опция, отключаемая владельцем, с индикатором в UI | P3 | DONE — волна 6 (lane25, PR #168, issue #155; закрыт также issue #177) |
| R-110 | VOICE-04 | Голосовой агентный цикл: речь → ASR → intent → структурированное действие через Gateway (AI-01) → подтверждение WRITE/CRITICAL голосом/на экране → исполнение → TTS-отчёт; полная корреляция в журнале; голос НЕ получает отдельный прямой путь, минуя Gateway | P2 | COVERED by R-082/R-084 (волна 5, triage v3.19.27) |

Горизонт D — вайб-кодинг с роутингом моделей:

|---|---|---|---|---|
| R-111 | VIBE-01 | Мульти-модельный пайплайн: генерация варианта патча → локальная проверка (tsc/pytest по затронутой области) → судья (следует AI-03, не дублирует) → Применение в PATCHMASTER → превью → apply; смена модели/провайдера на любом шаге прозрачна и логируется | P1 | DONE — волна 7 (lane36, issue #178): pipeline вариантов → self-check (verdict) → judge; REST /api/vibe/pipeline/run; VibeTab режим pipeline |
| R-112 | VIBE-02 | Роутинг по лимитам: автоматический перебор цепочки провайдеров при исчерпании daily/weekly квот (LIM-01), предпочтение локальным моделям, облако — после последнего локального лимита, с видимой пометкой приватности; роутинг моделей внутри одной задачи не меняет лимит — счётчик ведётся по провайдеру | P2 | COVERED by R-093 (v3.19.26, роутинг по задаче) |
| R-113 | VIBE-03 | Контекст-сборщик вайб-задачи: только нужные файлы ROADMAP/HANDOFF/продуктовые документы (следует AI-04), чек-лист версионирования в промпт-пакете, защита от утечки секретов и персональных данных в промпт | P2 | DONE — волна 6 (lane30, issue #160, draft PR `vibe/lane30-context-r113-df2011`: core/context.py + api/routes_context.py, см. §13 LANE30-CONTEXT) |

Горизонт E — зрелость экосистемы (только после стабилизации A–D):

|---|---|---|---|---|
| R-114 | ECOS-01 | OS-песочница для сторонних плагинов и скиллов (Windows AppContainer/restricted token, Linux namespaces/seccomp) с независимыми тестами запрета доступа к файлам и сети; отдельное решение вендора после аудита рисков | P3 | COVERED by core/sandbox (v3.19.19) |
| R-115 | ECOS-02 | Локальная память агентов: RAG по docs/ и истории задач, embeddings локальной моделью, источник к каждой выборке виден пользователю, недоверенный текст не расширяет полномочия (≈ MEM-домен chatgpt, см. §12) | P3 | DONE (lane31 RAG-DOCS, issue #161, волна 6: core/rag + /api/rag/*, docs/RAG.md) |
| R-116 | ECOS-03 | Marketplace скиллов — не раньше ECOS-01; по-popытке навязать утверждённому владельцу (ADR-07) | P3 | COVERED by R-062/R-063 (v3.19.19, маркетплейс) |

Приёмка горизонта A (из источника): запрос при включённом no-cloud не покидает loopback (проверяется сетевым стеком, не чтением кода); исчерпание лимита переключает цепочку без ручного вмешательства и фиксируется в журнале; подтверждения WRITE/CRITICAL работают одинаково для любой модели и провайдера; в CI — только fake servers, без реальных сетевых вызовов.

### 9.2 Домены, этапы и безопасность (источник: ROADMAP_chatgpt.md) — R-117..R-147
- **Статус на v4.0.0 (30.11.2026):** §9.2 полностью закрыт — волны 6–8 (wave 8 = lane43..47, PR #195): домены R-117..R-126 DONE, этапы R-127/R-131 DONE, R-128..R-133 COVERED (дубли §8), R-134..R-136 + R-147 DONE, DoD R-137..R-146 — аудит DONE (`docs/DOD_AUDIT.md`). Остаток вне активного плана: архив §9.3 (R-148..R-161) + §12 открытые вопросы — решение владельца.

Десять доменов (каждый — самостоятельная ось развития):

|---|---|---|
| R-117 | LOCAL | DONE — волна 7 (lane37, issue #179) |
| R-118 | ROUTE | DONE — волна 7 (lane37, issue #179) |
| R-119 | MEM | DONE — волна 7 (lane38, issue #180) |
| R-120 | SKILL | DONE — волна 7 (lane37, issue #179) |
| R-121 | MCP | Стандартизированный инструментальный слой (клиент + сервер) — DONE: волна 8 (lane43, issue #191): `core/mcp/domain.py` + `GET /api/mcp/domain/status` (read-only, без side-effects) + панель домена в McpTab |
| R-122 | VIBE | DONE — волна 7 (lane38, issue #180) |
| R-123 | OBS | DONE — волна 7 (lane38, issue #180) |
| R-124 | VOICE | Голосовой интерфейс (push-to-talk в первую очередь, wake word позже) — DONE: волна 8 (lane44, issue #190): `core/voice/domain.py` + `GET /api/voice/domain/status` (backends/loop/e2e p50-p95/канал PTT/метрики) + панель VoiceTab |
| R-125 | DESK | Понимание экрана и управление ПК — DONE: волна 8 (lane45, issue #192): `core/screen/domain.py` + `GET /api/screen/domain/status` (backends, VLM-tier, метаданные shot, gate-счётчики) + панель ScreenTab |
| R-126 | AUTONOMY | BACKLOG — после волны 5 (triage v3.19.27, решение 2) — DONE: волна 8 (lane46, issue #194): `core/vibe/autonomy.py` + `GET /api/vibe/autonomy/status` (runs/лимиты/kill-switch/журнал) |

Десять этапов реализации (последовательность, не фазы с датами):

|---|---|---|
| R-127 | Этап 0. Стабилизация | DONE — волна 6 (lane33, issue #163): doctor `core/doctor.py` + read-only `GET /api/doctor` (python/node/git/ollama, порты 8080/5173, права data/, размер dist/, версии; статусы ok/warn/error + рекомендации; бюджет ≤15 мин), `tests/test_doctor.py`; см. §13 LANE33-DOCTOR-E2E |
| R-128 | Этап 1. Local AI Core | COVERED — дублирует закрытые §8 (R-069..R-115); детали в ROADMAP_ARCHIVE.md |
| R-129 | Этап 2. Model Router | COVERED — дублирует закрытые §8 (R-069..R-115); детали в ROADMAP_ARCHIVE.md |
| R-130 | Этап 3. Memory & Knowledge | COVERED — дублирует закрытые §8 (R-069..R-115); детали в ROADMAP_ARCHIVE.md |
| R-131 | Этап 4. Skills | DONE — волна 6 (lane33, issue #163): набор 20 типовых e2e-задач `tests/test_e2e_typical_tasks.py` (REST без моков + fake-git-репо для repos.status; метрика ≥90% = 18/20, skip при отсутствии ollama/git); см. §13 LANE33-DOCTOR-E2E |
| R-132 | Этап 5. MCP | COVERED — дублирует закрытые §8 (R-069..R-115); детали в ROADMAP_ARCHIVE.md |
| R-133 | Этап 6. Vibe Coding | COVERED — дублирует закрытые §8 (R-069..R-115); детали в ROADMAP_ARCHIVE.md |
| R-134 | Этап 7. Voice | PLANNED — волна 7 (triage v3.19.29, решение владельца) — DONE: волна 8 (lane44, issue #190): доменный статус voice + PTT-индикация в UI |
| R-135 | Этап 8. Desktop Agent | PLANNED — волна 7 (triage v3.19.29, решение владельца) — DONE: волна 8 (lane45, issue #192): доменный статус computer-use + панель в ScreenTab |
| R-136 | Этап 9. Автономные сценарии | PLANNED — волна 7 (triage v3.19.29, решение владельца) — DONE: волна 8 (lane46, issue #194): сводка сценариев по mode в `GET /api/vibe/autonomy/status` |

Критерии готовности каждой initiatives (10 полей, из §9 источника):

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

- **Статус (R-137..R-146):** DONE (аудит) — волна 8 (lane47, issue #193): `docs/DOD_AUDIT.md` (матрица lane × 10 полей DoD) + `tests/test_dod_audit.py`.

Безопасность (модель уровней, из §7 источника) — применяется ко всем доменам:

#### R-147 · Безопасность: READ/WRITE/CRITICAL + обязательные свойства

- **Статус:** DONE — волна 8 (lane46, issue #194): deny-by-default для unknown permissions (`classify_permission` → CRITICAL, `guards.unknown_permission_guard`), `GET /api/security/permissions` (политика + pending confirmations, redacted), аудит в `core/audit`.
- **Суть:** READ — чтение разрешённых данных/просмотр/поиск (разрешено только в scopes); WRITE — изменение файлов и данных (подтверждение + узкая политика); CRITICAL — удаление, необратимые операции, внешняя отправка, системные изменения (отдельное явное подтверждение). Точная классификация должна соответствовать существующей модели безопасности.
- **Обязательные свойства:** deny-by-default для новых инструментов; минимальные полноценные разрешения; проверка scopes на стороне Gateway, не только в UI; отдельное подтверждение опасных действий; аудит агента и инструментов; защита от prompt injection в документах, страницах, результатах инструментов; ограничения доступа к файловой системе; изоляция выполнения кода и команд; безопасная обработка секретов; запрет неявного cloud fallback; возможность остановки; тесты разрешённых и повышенных прав.

Критерии успеха продукта (из §11 источника): работа с локальными моделями как с управляемым набором специализаций; автоматический выбор модели по типу задачи; локальные документы и код без облака; создание и запуск Skills; MCP-инструменты через контролируемый шлюз; агент мультиагентную работу на проектом; действия видны онлайн; diff, тесты и артефакты при изменениях; управление системой голосом; работа на экране и контроль пользователя при опасных действиях; переключение облачных моделей только по выбранным правилам и бюджету. Главный критерий — не количество моделей, а надёжность: drmAIcu помогает завершить реальные задачи при сохранении приватности, контроля и предсказуемости.


### 9.4 Дальнейший план v4.1+ (30.11.2026) — по важности (P0..P3) и скорости внедрения

База: остаток R-148..R-161 (`docs/ROADMAP_ARCHIVE.md` §9.3, PRIORITIZED) + закрытые owner-вопросы §12.3/§12.4/§12.5. Новые ID — R-171..R-182 (append-only, ADR-15). Скорость: «быстро» ≈ 1 lane (1 PR), «средне» ≈ 2–3 lane, «долго» = фаза (несколько волн).

| R-ID | Направление (закрывает из §9.3) | Суть | Приоритет | Скорость | Зависимости |
|---|---|---|---|---|---|
| R-171 | QUOTA-LEDGER (этап 1, R-148) | Quota Ledger (SQLite): used_tokens/requests по окнам minute/day/week, hard-stop бюджета, CLI `drmaicu usage` + экспорт CSV; REST `/api/quota/*` + панель в UI; база — R-090 audit | P1 | быстро | R-090 DONE; DONE — волна 9, lane48, issue #197 → PR #218 |
| R-172 | ROUTER-PROFILES (этап 5, R-152) | Профили политик `private`/`balanced`/`vibe_coding` в UI + hot-reload `data/router/policy.json`, переключение без рестарта | P1 | быстро | R-118 DONE, ADR-12; DONE — волна 9, lane49, issue #198 → PR #210 |
| R-173 | TASK-BENCH (этап 2, R-149) | Набор из 20 file-based задач: цель ≥90% успеха локально без деструктивных действий; результаты — в obs-метрики и отчёт | P1 | средне | R-074/R-075, R-131 e2e; DONE — волна 9, lane53, issue #202 → PR #216 |
| R-174 | E2E-REGRESSION (этап 9, R-156) | Сквозной regression-pack по всем доменам (voice / screen / vibe / mcp / router / memory) в CI на каждый PR | P1 | средне | все lane v4.0.x DONE; DONE — волна 9, lane54, issue #203 → PR #212 |
| R-175 | DOC-DRIFT-GATE (этап 14, R-161) | CI-gate: дрейф версий в README/ARCHITECTURE/USER_GUIDE vs `version.py` (сейчас ручная проверка, lane39) + no-hard-wrap уже в test_docs_hygiene | P1 | быстро | LINT-01 (PR #186); DONE — волна 9, lane50, issue #199 → PR #208 |
| R-176 | SCREEN-STAB (этап 4, R-151) | computer_use_success_rate к целевому уровню: улучшение UIA-first, локальный VLM-tier, меньше vision-fallback | P1 | средне | R-085..R-089, R-125/R-135 DONE; DONE — волна 9, lane55, issue #204 → PR #217 |
| R-177 | VOICE-QUALITY (этап 3, R-150) | Измеримый RU-bench: WER ≤ 6% (ASR local), p95 ≤ 800 ms (TTS local); CI-bench + алерты в `/api/obs/alerts` | P2 | средне | R-107/R-108 DONE; DONE — волна 9, lane56, issue #205 → PR #211 |
| R-178 | MEMORY-PERSONA (этап 6, R-153) | Персонализация памяти агента: профили, экспорт/импорт, «забывание» по TTL; без утечек секретов (redaction) | P2 | средне | R-119 DONE, R-099 |
| R-179 | OBS-DASHBOARD (этап 10, R-157) | Единая сводная панель «этап / срок / результат» из obs-метрик (§10.1) — read-only `/api/obs/summary` | P2 | быстро | R-123, R-094 DONE; DONE — волна 9, lane51, issue #200 → PR #213 |
| R-180 | REAUDIT-GATE (этап 11, R-158) | Регулярный DoD re-audit + CI-gate на структуру §13/DOD_AUDIT (test_dod_audit уже есть — расширить на свежесть) | P2 | быстро | R-137..R-146 DONE; DONE — волна 9, lane52, issue #201 → PR #207 |
| R-181 | SKILL-ECOSYSTEM (этапы 7–8, R-154/R-155) | Marketplace v2: подпись skill-пакетов (ADR-07), install/update/rollback, витрина; без автопубликации | P2 | долго | R-062/R-063 DONE, ADR-07 |
| R-182 | EDGE-REMOTE (R-065, AUTO-02) | Остаётся DEFERRED по ADR-08 (безопасность remote-режима); revisit после review Phase E — не начинать раньше R-171..R-180 | P3 | долго | ADR-08 |

**Рекомендуемый порядок внедрения:** сначала «быстро + P1» — R-171, R-172, R-175 (и «быстро + P2» R-179, R-180) одной волной (~5 lane, 1 PR на lane); затем «средне» — R-173, R-174, R-176, R-177, R-178 (волны 2–3); далее «долго» — R-181 (v4.2), R-182 (DEFERRED).
- **Волна 9 (запущена 30.11.2026):** issue #197..#206 → lane48..lane57 (PR #207..#218); **R-175, R-172, R-171, R-180, R-179, R-174, R-173, R-176, R-177 DONE** — lane50 PR #208 (`8374f3c`), lane49 PR #210 (`3fe03c2`), lane48 PR #218 (`2763ca9`), lane52 PR #207 (`a875f2e`), lane51 PR #213 (`8a0d83b`), lane54 PR #212 (`53979ac`), lane53 PR #216 (`93e6bfa`), lane55 PR #217 (`aeff29a`), lane56 PR #211 (`45536c3`).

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
- **Решения владельца (30.11.2026, v4.0.0+):** п.1 — доступность облачных провайдеров/ключей: read-only `GET /api/providers/availability` (ключи не раскрываются — только bool + квоты); п.2 — голосовой интерфейс ТОЛЬКО русский: `language` принудительно `ru` (core/voice/store.py + /api/voice/transcribe|turn); п.4 / §12.5 R-073 — встроенный llama.cpp и все локальные движки: `local_engines` в /api/providers/availability + `engine_modes()` (external_server/embedded) в core/providers/llamacpp.py.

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
| RELEASE-3.19.21 | 29.11.2026 | UX wave 2: R-163..R-167 DONE (MD-таб, fix-backends, cleanup v2, архив roadmap, UI-proposals); roadmap slimmed → ROADMAP_ARCHIVE.md; релиз v3.19.21 |
| LANE14-SKILL-IMPORT | 29.11.2026 | Issue #134, ветка `vibe/lane14-skill-import-r076-df2011` (draft PR): R-076 OPEN→DONE — импорт skill-пакетов без доверия к коду (import-before-trust): новый `core/skills/import_guard.py` (scan dir/.zip: allowlist + symlink/reparse + zip-traversal + лимиты, fail closed; sha256 + content hash; manifest.json — подпись+hash проверяются ВСЕГДА; sandbox-контракт `core.sandbox.verify_package` lazy-import, недоступен → fail closed; contract validate; unified diff; single-use `ReviewTokenStore` TTL 15 мин), `core/skills/manager.py` (`preview_import`, `import_package(..., review_token, sandbox_verified)` — rev/validate обязателен: rev/revs в index.json + повторный hash после записи с rollback при mismatch; `validate_installed` → `GET /api/skills/{name}/verify`; imported-пакет без access → default READ; capabilities отдают нормализованный `level` — фикс аудита R-067 в своих файлах), `core/skills/marketplace.py` (`sandbox_verified=True` после своей проверки), `core/skills/models.py` (SkillRecord.imported), `api/routes_skills.py` (`POST /api/skills/import/preview`, `review_token` в `/import`, `GET /{name}/verify`), UI `src/components/tabs/SkillsTab.tsx` (Preview → Импорт с token, 🛡 Verify, rev/signed-бейджи), `src/hooks/useSkills.ts`, `src/services/skills.ts`, `src/types/index.ts` (SkillImportPreviewResult/SkillVerifyResult/SkillImportChecks, level, rev/revs/signed), `docs/SKILLS.md` §8 import-before-trust + §2/§3 (level, новые эндпоинты), `tests/test_skills_import_guard.py` (18); ROADMAP §8.3 R-076 → DONE; CHANGELOG append (CRLF); версия НЕ повышена (запрещённая зона lane14; релиз v3.19.22 после merge); core/plugins/**, gateway в agent_engine.py, core/sandbox/** (только lazy-import) НЕ тронуты — находки аудита R-067 туда только репортом |
| LANE15-MCP-SERVER | 29.11.2026 | Issue #135, ветка `vibe/lane15-mcp-server-r079-df2011` (draft PR): R-079 OPEN→DONE — drmAIcu как MCP-сервер, экспорт ТОЛЬКО READ (fail closed): новый `core/mcp/capability_export.py` (mapping capability→MCP tool, обязательная классификация read, свои tools `drmai_*` — диагностика / обновления read-only / repos READ через Gateway, redaction SEC-02 через secrets-модуль + OBS-01), `core/mcp/server.py` (tools/list = Gateway READ + `drmai_*`; tools/call fail closed → -32602; stdio-аудит в stderr), `core/mcp/auth.py` (`export_read_only`), `api/routes_mcp.py` (read-only `GET /api/mcp/server/tools` + `GET /api/mcp/server/export`), UI `McpTab.tsx` + `src/services/mcp.ts` + `src/types/index.ts`; `docs/MCP_INTEGRATION.md` §8; тесты `tests/test_mcp_server_export.py` (12: fake MCP client stdio + e2e REST, `tests/mcp_fake_server.py`); ROADMAP §8.3 R-079 → DONE; CHANGELOG append (CRLF); версия НЕ повышена (релиз v3.19.22 — после merge lane15) |
| LANE16-VOICE | 29.11.2026 | Issue #136, ветка `vibe/lane16-voice-fb847e` (draft PR): R-080/R-081/R-083 AUDIT/OPEN→DONE — STT-аудит `core/voice/stt_audit.py` (матрица «модель → поддержка», бенчмарк WER/latency p50/p95/RTF только локально, отчёт `data/voice/stt_audit.json` в .gitignore), микрофонный канал `core/voice/channel.py` (VAD+PTT, индикация записи, ASR local_only — аудио не уходит в облако, cloud только opt-in R-037), TTS-ответ (`tts.enabled`/voice/speed/speak_answers); REST `api/routes_voice.py`: +GET /api/voice/audit, +POST /api/voice/audit/run, +GET /api/voice/voices, +POST /api/voice/tts/config, +GET /api/voice/channel/state, +POST /api/voice/channel/push|reset (mutating — origin-guard); UI VoiceTab + `src/services/voice.ts` + types; `docs/VOICE.md`; тесты `tests/test_voice_stt_audit.py` + `tests/test_voice_channel.py` (моки, без моделей); CHANGELOG append (CRLF); CI green (pytest + typecheck/build) |
| LANE18-SCREEN-UIA | 29.11.2026 | Issue #138, ветка `vibe/lane18-screen-uia-r085-r086-df2011` (draft PR): R-085/R-086 AUDIT/OPEN→DONE — UIA-аудит (`core/screen/uia_audit.py`: read-only enumeration, матрица приложение→доступно yes/partial/no, `data/screen/uia_audit.json` (gitignored), REST `/api/screen-auto/uia/audit` + POST `.../run` в `api/routes_screen_auto.py`, `UIABackend.walk()` в `core/screen/automation.py`, панель в `AutoTab.tsx`, OBS `screen.uia.audit.*`) + vision-индекс экрана (`core/screen/index.py`: capture → локальная VLM → `data/screen/index/` (latest.json + entries, retention), VRAM-aware: lock + read-only снапшоты obs/router matrix через `load_json_storage`, REST `/api/screen/index/{status,latest,query}` + POST `/refresh` в `api/routes_screen.py`, панель в `ScreenTab.tsx`, OBS `screen.index.*`); тесты `tests/test_screen_uia_audit.py` + `tests/test_screen_vision_index.py` (моки, без моделей/экрана); `.gitignore` (`data/screen/index/`, `data/screen/uia_audit.json`); docs/SCREEN.md + docs/SCREEN_AUTOMATION.md §9; CHANGELOG append (CRLF); версия НЕ повышена (релиз v3.19.22 после merge — владелец); CRITICAL-gate не ослаблен (аудит/индекс — read-only по экрану) |

| LANE17-LOCAL-CORE | 29.11.2026 | Issue #137, ветка `vibe/lane17-local-core-*` (draft PR): §8.2 R-069..R-072 DONE — `core/providers_profile.py` (единый профиль локальных провайдеров, unification AI-02: `agent_engine.PROVIDER_PROTOCOL_META` оттуда), ADR-09 ACCEPTED + R-070 local-first (engine `_get_candidates` local-first, cloud только opt-in `allow_cloud`; matrix `lookup` `allow_cloud:false`; пометка в UI/логах), R-071 VRAM/resources (claims, приоритеты screen>voice>agents>router через ResourceGovernor, `unsupported ≠ 0` по OBS-01), R-072 `core/model_registry.py` (size/quant/last_used/purposes chat/vision/stt/tts/code, envelope STORAGE_CONTRACT §8.1, `data/models/` в .gitignore); REST `api/routes_providers.py` (`/api/providers/{policy,profiles,probe}`, `/api/models/registry/*`, `/api/models/resources/*`; SSRF-gap `/api/{bionic,ollama}/models` закрыт validate_url), UI ProvidersTab (LocalCorePanel + cloud opt-in toggle) + ModelsTab (редактор реестра + VRAM), `src/types/index.ts`, тесты `tests/test_providers_profile.py` + `tests/test_model_registry.py`; релиз — v3.19.22 (владелец релиза, lane17 вливается последней) |
| RELEASE-3.19.22 | 29.11.2026 | Wave 3: R-069..R-072, R-076, R-079, R-080/R-081/R-083, R-085/R-086 DONE; ADR-09 ACCEPTED; аудиты R-066..R-068 закрыты; PR #139–#143 (lane14–lane18) смержены; релиз v3.19.22; далее §8.4 R-082/R-084, §8.5 R-087..R-089, §8.6 |
| RELEASE-3.19.23 | 29.11.2026 | Локальный патч: R-168 DONE — MD-таб динамический список документов (`GET /api/docs/list`, все *.md из корня + docs/), `docs/ROADMAP.md` deprecated в UI, ссылки в HANDOFF/README/ARCHITECTURE/OPERATIONS → ROADMAP_CONSOLIDATED.md; релиз v3.19.23 |
| RELEASE-3.19.24 | 29.11.2026 | Локальный патч: R-169 DONE — MD-таб: описания на кнопках, важные доки первыми, аудиты в конце (`_MD_LIST_FEATURED`/`_MD_LIST_DESC` в `/api/docs/list`); ревью roadmap обновлено; релиз v3.19.24 |
| RELEASE-3.19.25 | 29.11.2026 | Локальный патч: R-170 (UPD-08) DONE — мастер обновлений не зависает на шаге 2 при отсутствии входящих (behind=0); релиз v3.19.25; далее — волна 4 (§8.6 R-090/R-091/R-093/R-094 + §8.5 R-087..R-089, lane19–lane23) |
| LANE21-ROUTER-TASK | 29.11.2026 | Issue #146, ветка `vibe/lane21-router-task-df2011` (draft PR): §8.6 R-093/R-094 OPEN→DONE — R-093 ROUTE-02: роутинг по типу задачи (`core/router/matrix.py`: TASK_KINDS += stt/tts/screen, screen→vision R-086, merge purposes/size_gb из `core/model_registry` как VRAM-лимит, `simulate(task)` read-only + reason trace, `task_kinds()`; REST `api/routes_router.py`: read-only `GET /api/router/tasks` + `POST /api/router/simulate`; UI RouterTab: overview task→model + trace + purposes) + R-094 VIBE-METRICS (`core/obs.py` аддитивно: `vibe_metrics()`, snapshot['vibe'] + gauges/counters vibe.*, `/api/obs/metrics` отдаёт; UI VibeTab панель); `src/types/index.ts`; `tests/test_router_matrix_task.py` + `tests/test_obs_vibe_metrics.py` (16); ROADMAP §8.6 → DONE; CHANGELOG append (CRLF); version НЕ повышена (v3.19.25); CI green (pytest + typecheck/build) |
| LANE19-QUOTA-AUDIT | 29.11.2026 | Issue #144, ветка `vibe/lane19-quota-audit-r090-df2011` (draft PR): §8.6 R-090 AUDIT→DONE — `core/router/quota.py` (`classify_response()`: единый разбор 429/401/402/quota/rate-limit из HTTP-ответов (status + body + headers Retry-After / x-ratelimit-*), класс `quota_exhausted|auth_failed|rate_limited|server_error|unknown`, fail-closed: unknown ≠ quota; `record_error()`/`error_audit()`: daily/weekly счётчики, окна UTC day / ISO week, источник, state `providers.<pid>.audit` в `data/router/quota.json`), `core/providers_profile.py` (`quota_audit` в profiles), `api/routes_providers.py` (`GET /api/providers/quota-audit[/{provider}]`, `POST /api/providers/quota-audit/record` — origin-guard SEC-01; `POST /api/providers/ping` пишет recorded не-200, source=ping), UI ProvidersTab (badges QUOTA/RATE-LIMIT/AUTH/5XX на провайдерах) + `src/types/index.ts`, `tests/test_quota_audit.py` (+ расширен `tests/test_router_quota.py`), docs/AUDIT_PROVIDERS.md §7 + ROUTER.md §11; CHANGELOG append (CRLF); версия НЕ повышена (релизер); failover/triggers (lane20) не тронуты |
| LANE20-FALLBACK-CHAIN | 29.11.2026 | Issue #145, ветка `vibe/lane20-fallback-chain-r091-df2011` (draft PR): §8.6 R-091 OPEN→DONE — авто-цепочка fallback local → cloud-A → cloud-B в `core/router/{failover,triggers}.py`: триггер quota 429 на любом hop (ADR-12 §12.1) + local-hop `local_unavailable`/`timeout` (opt-in политикой `local_switch_triggers`, дефолт — строгий 429-only); ADR-09 `allow_cloud=false` — cloud вне цепочки (приоритет task → data/router/config.json → settings.json); health pre-check локальных hop (`health_check`, fail-open, SSRF-guard); политика `chain_order`/`max_hops`/`cooldown_sec` (whitelist `save_config`); каждый hop — OBS-01 `router.failover.*` + journal (`skip_health`/`switch`/...) + счётчики (`router.local_switches`, `router.health.skipped`) с correlation_id; explain/status показывают политику; `docs/FAILOVER.md` секция R-091; `tests/test_failover_chain.py` (+12) + `tests/test_failover_triggers.py` (+7), старые кейсы не тронуты; CHANGELOG append (CRLF); версия НЕ повышена (релиз после merge — владелец) |
| LANE23-SCREEN-GUARD | 29.11.2026 | Issue #148, ветка `vibe/lane23-screen-guardrails-df2011` (draft PR): R-088/R-089 OPEN→DONE — `core/screen/guardrails.py` (новый: политика `data/screen/guardrails.json`, envelope STORAGE_CONTRACT, fail-closed на corrupt/unknown schema + no-downgrade lock; whitelist/blacklist apps/windows по process name/title; запрет injection в системные окна UAC/Credential UI и sensitive-поля паролей по AutomationId/Name/ClassName; fail-closed unknown→block; нарушения → OBS-01 `screen.guardrails.violation` + journal), REST `GET /api/screen-auto/guardrails(+/violations)` + mutating `POST .../guardrails/check` + `.../guardrails/policy` (origin-guard, 400/409) в `api/routes_screen_auto.py`; R-089 READ-режим: `uia_audit.read_context()` (read-only enumeration, redaction паролей/SEC-02) + `GET /api/screen/context` (read-only, correlation_id) в `api/routes_screen.py`; UI ScreenTab секции R-088/R-089 + типы `src/types/index.ts`; `tests/test_screen_guardrails.py` + `tests/test_screen_read_context.py`; `.gitignore` (`data/screen/guardrails.json`); docs/SCREEN_AUTOMATION.md §10 + docs/SANDBOX.md; CHANGELOG append (CRLF); версия НЕ повышена (запрещеннао lane23; релиз — волна 4 после merge lane19–lane23) |
| LANE22-SCREEN-UIA2 | 29.11.2026 | Issue #147, ветка `vibe/lane22-uia-actions-r087-df2011` (draft PR): R-087 OPEN→DONE — UIA-first действия (клик/ввод/hotkeys): новый `core/screen/uia_actions.py` (`UIAActions.resolve/execute`: vision-index → UIA element → Invoke/Value pattern → vision-fallback bbox_abs; capabilities `screen.uia.*` = WRITE/confirm через Gateway R-018, dry-run, rate limit min_interval+max_per_minute, abort; password-field/system-dialog heuristics; ввод в журнал только text_chars, SEC-02), `core/screen/index.py` (+`uia_needles`/`resolve`: vision-index → UIA needles + point), REST `api/routes_screen_auto.py` (read-only `GET /api/screen-auto/uia/actions`; mutating origin-guard `POST /api/screen-auto/uia/resolve` dry-run + `POST /api/screen-auto/uia/action` — Gateway; abort также UIA), UI `ScreenUiaActionsPanel.tsx` в `ScreenTab.tsx` + типы `src/types/index.ts`, `tests/test_screen_uia_actions.py` (31, моки без моделей/экрана); docs/SCREEN_AUTOMATION.md §10; CHANGELOG append (CRLF); версия НЕ повышена (запрещенная лана — релиз после merge lane22) |
| RELEASE-3.19.26 | 29.11.2026 | Волна 4 (lane19–lane23, issue #144–#148 → PR #149–#153, все CI зелёные, смержены): §8.6 R-090/R-091/R-093/R-094 DONE + §8.5 R-087/R-088/R-089 DONE; релиз v3.19.26; далее §8.4 R-082/R-084 (voice intent) |
| RELEASE-3.19.27 | 29.11.2026 | Roadmap triage: волна 5 = R-082/R-084/R-092 (решение 1), волна 6 = R-073, R-095, R-107..109, R-097..099, R-113/115, R-134..136; R-065 и backlog — позже; §9 покрытые закрыты COVERED, §9.3 вынесена в архив; релиз v3.19.27 |
| RELEASE-3.19.28 | 29.11.2026 | Волны 5+6 (lane24–lane31, lane33; issue #154–#163 → PR #164–#171, CI green, merge в main): §8.4 R-082/R-084, §9.1 R-095/R-097/R-098/R-099/R-107/R-108/R-113/R-115, §9.2 R-127/R-131 DONE; в работе lane26 (R-092), lane32 (R-073); релиз v3.19.28 |
| RELEASE-3.19.29 | 29.11.2026 | Хвост волн 5+6 (lane26, lane32; issue #156/#162 → PR #173/#172, CI green, merge в main): §8.6 R-092 DONE (self-check в песочнице), §8.2 R-073 DONE (llama.cpp провайдер); фикс flaky rag-теста; релиз v3.19.29 |
| RELEASE-3.19.30 | 29.11.2026 | Волна 7 (lane34/lane36/lane37/lane38; issue #176/#178/#179/#180 → PR #182–#185, CI green, merge в main): §9.1 R-096 DONE (единый роутер route()+envelope sse-v1, no-cloud toggle), R-111 DONE (vibe pipeline: варианты → self-check → judge); §9.2 R-117/R-118/R-120 DONE (local health, router policy, skill run), R-119/R-122/R-123 DONE (memory, vibe presets, obs alerts); релиз v3.19.30 |
| LANE38-DOMAINS-B | 29.11.2026 | Issue #180, ветка `vibe/lane38-domains-b-r119-r122-r123-df2011`: §9.2 R-119/R-122/R-123 → DONE — R-119 `core/memory/` (jsonl-память, remember/forget/search, REST /api/memory/*, gitignore state); R-122 `core/vibe/presets.py` (пресеты цикла, REST /api/vibe/presets, select в VibeTab); R-123 `core/alerts.py` (правила data/obs/alerts.json + check против метрик, REST /api/obs/alerts); `tests/test_lane38_domains.py` (3); CHANGELOG CRLF; версия НЕ повышена |
| LANE43-MCP | 29.11.2026 | Issue #191, ветка `vibe/lane43-47-domains-4h-df2011` (draft PR #195): §9.2 R-121 → DONE — доменный статус MCP: `core/mcp/domain.py` (servers/tools→capabilities mapping/метрики mcp.*/targets §10.1, без side-effects), read-only `GET /api/mcp/domain/status`, панель в McpTab, `tests/test_lane43_mcp_domain.py` (3); docs append `docs/MCP_INTEGRATION.md`; версия НЕ повышена |
| LANE44-VOICE | 29.11.2026 | Issue #190, ветка `vibe/lane43-47-domains-4h-df2011` (draft PR #195): §9.2 R-124+R-134 → DONE — доменный статус voice: `core/voice/domain.py` (backends/tiers, loop e2e p50/p95, канал PTT, consent redacted, метрики voice.*), read-only `GET /api/voice/domain/status`, панель в VoiceTab, `tests/test_lane44_voice_domain.py` (3); docs append `docs/VOICE.md`; версия НЕ повышена |
| LANE45-DESK | 29.11.2026 | Issue #192, ветка `vibe/lane43-47-domains-4h-df2011` (draft PR #195): §9.2 R-125+R-135 → DONE — доменный статус computer-use: `core/screen/domain.py` (backends, активный VLM-tier, метаданные последнего shot без пикселей, gate/automation счётчики, computer_use_success_rate), read-only `GET /api/screen/domain/status`, панель в ScreenTab, `tests/test_lane45_screen_domain.py` (3); docs append `docs/SCREEN.md`; версия НЕ повышена |
| LANE46-AUTONOMY-SEC | 29.11.2026 | Issue #194, ветка `vibe/lane43-47-domains-4h-df2011` (draft PR #195): §9.2 R-126+R-136+R-147 → DONE — `core/vibe/autonomy.py` + read-only `GET /api/vibe/autonomy/status` (runs/лимиты/kill-switch/журнал, сценарии по mode, security-политика, pending confirmations redacted); R-147 deny-by-default: append в `core/plugins/permissions.py` (`classify_permission`/`is_known_permission`, unknown → CRITICAL) + `guards.py` (`unknown_permission_guard`) + `core/audit` (`permission_policy_report`) + read-only `GET /api/security/permissions`; панель в AutoTab; `tests/test_lane46_autonomy_sec.py` (4); docs append; версия НЕ повышена |
| LANE47-DOD-AUDIT | 29.11.2026 | Issue #193, ветка `vibe/lane43-47-domains-4h-df2011` (draft PR #195): §9.2 R-137..R-146 → DONE (аудит) — `docs/DOD_AUDIT.md` (матрица LANE × 10 полей DoD §10.2, ссылки на issue/PR/тесты) + `tests/test_dod_audit.py` (структурные инварианты §13/DOD_AUDIT); версия НЕ повышена |
| RELEASE-4.1.0 | 30.11.2026 | Release v4.1.0: волна 9 (R-175 DOC-DRIFT-GATE, PR #208) + UI shell «Бар B» (PR #214 merge `c958108` + fix `047ecf5`): SideRail 56↔240, шапка 32px, подвал 72px, i18n RU/EN, темы/редактор блоков, Updates variant 3, 10s version poll + toast без автопримения; version.py/package.json/package-lock.json → 4.1.0 (так же бейджа для апдейтера консоли в main: remote 4.1.0 > local 4.0.1); бейджи 5 доков → 4.1.0 (R-175 gate); CHANGELOG §v4.1.0 финализирован (CRLF); full pytest green, tsc+build green |
| RELEASE-4.0.0 | 29.11.2026 | Major bump 3.19.30 → 4.0.0 (Vision 4.x complete: фазы B–E + волна 8 доменов §9.2): волна 8 (lane43..47; issue #190..#194 → PR #195, CI green 7/7, merge в main) — §9.2 R-121/R-124/R-125/R-126/R-134/R-135/R-136/R-147 DONE, R-137..R-146 DoD-аудит DONE; version.py + package.json + package-lock.json; CHANGELOG v4.0.0 (CRLF) |
| V4-CLOSE-92 | 30.11.2026 | §9.2 полностью закрыт на v4.0.0 (волна 8, lane43..47, PR #195, CI green): R-117..R-127 DONE, R-128..R-133 COVERED (§8), R-134..R-136/R-147 DONE, R-137..R-146 DoD-аудит DONE (`docs/DOD_AUDIT.md`); остаток — `docs/ROADMAP_ARCHIVE.md` §9.3 (R-148..R-161, PRIORITIZED, без lane) + §12.3/12.4/12.5 открытые вопросы (решение владельца) |
| OWNER-DECISIONS | 30.11.2026 | §12.3 п.1 (cloud availability: GET /api/providers/availability), п.2 (RU-only voice: language=ru clamp), п.4/§12.5 R-073 (llama.cpp embedded + локальные движки): `api/routes_providers.py` (+57), `core/providers/llamacpp.py` (engine_modes), `core/voice/store.py` + `api/routes_voice.py` (RU clamp); `tests/test_owner_decisions.py` (4); PR #186 смержен (lint-гейт) |
| UI-SHELL-V3 | 30.11.2026 | Appearance-only UI rework (логика не меняется): рельс «Бар B» 56↔240px по шеврону (группы emerald/sky/fuchsia, RU: Консоль/Агенты/Голос/Экран/Настройки, остальные вкладки English, tooltip-описание при наведении, бейджи, шестерёнка «Настройки» внизу) — `src/components/layout/SideRail.tsx`; тонкая шапка 32px (логотип, текущая вкладка, бордерный кластер дисков с dropdown, колокольчик действий, чип версии, янтарная кнопка «Обновить до vX») — `Header.tsx`; подвал 72px в 2 ряда (метрики RAM/VRAM/CPU/диск/сеть со спарклайнами, min/max и ховер-деталями; ряд статуса: точки сервисов, модель, последнее событие, аптайм, язык) — `Footer.tsx` + `useSystemResources`; i18n RU(default)/EN (`src/i18n.ts`, `src/utils/prefs.ts`: язык, тема dark/light, плотность comfort/compact, редактор видимых блоков, автосворачивание рельса — SettingsModal, localStorage); Updates-вкладка «вариант 3» (4 KPI-карточки с датами YYYY.MM.DD HH.MM МСК, шаги с elapsed/ETA, единый журнал = события + env-steps + patchLog); фоновая проверка версий каждые 10 с (`POLL_INTERVALS.UPDATE_CHECK`, `useVersionWatch`) + одноразовый toast на новую версию GitHub, автоприменение НЕ выполняется; backend: `versions().dates` (commit date per ref), `/api/system/resources` +cpu_percent/disks/net/uptime_seconds (stdlib-only); тесты: `tests/test_ui_shell_resources.py`, `test_update_versions.py` (+dates), `update_presentation.test.mjs` (+formatMsk/formatDurationSec/stepTimings), UI-тесты nav переведены на SideRail; ветка `vibe/ui-shell-variant-d-appearance-c8d0a0`, PR — по явной команде владельца |

| LANE37-DOMAINS-A | 29.11.2026 | Issue #179, ветка `vibe/lane37-domains-a-r117-r118-r120-df2011`: §9.2 R-117/R-118/R-120 → DONE — R-117 `core/local.py` + `api/routes_local.py` (единый health локальных движков, REST read-only, чип в RouterTab); R-118 `core/router/policy.py` (data/router/policy.json, preferred_provider_by_kind/no_cloud/max_vram_gb, хук в matrix._evaluate, REST GET/POST /api/router/policy); R-120 `core/skills/runner.py` + `POST /api/skills/run` (origin-guard, redaction params, WRITE — с token) + кнопка Run в SkillsTab; `tests/test_lane37_domains.py` (6); CHANGELOG CRLF; версия НЕ повышена |

| LANE36-VIBE-PIPELINE | 29.11.2026 | Issue #178, ветка `vibe/lane36-vibe-pipeline-r111-df2011`: §9.1 R-111 BACKLOG→DONE — `core/vibe/orchestrator.py` (self-check verdict dict в variants/report, self-check пометка в judge-listing), REST append `api/routes_vibe.py` `POST /api/vibe/pipeline/run` (patch без автоприменения), VibeTab режим `pipeline`, `src/types/index.ts` (VibePipeline*), `tests/test_vibe_pipeline.py` (5); CHANGELOG CRLF; версия НЕ повышена |

| LANE34-ROUTER-UNIFIED | 29.11.2026 | Issue #176, ветка `vibe/lane34-router-unified-r096-df2011`: §9.1 R-096 OPEN→DONE — `core/router/matrix.py` (TASK_KINDS +judge/fast, caps fast→chat/judge→reasoning, `global_allow_cloud()` из settings.json с кэшем mtime, публичный `route()`), `core/router/envelope.py` (sse-v1), REST append `api/routes_router.py` (`GET /api/router/route/default`, `GET /api/router/envelope`), RouterTab чип no-cloud, `tests/test_router_unified.py` (6); CHANGELOG CRLF; версия НЕ повышена |

| LANE26-VIBE-SELFCHECK | 29.11.2026 | Issue #156, ветка `vibe/lane26-vibe-selfcheck-r092-df2011` (draft PR): §8.6 R-092 OPEN→DONE — `core/vibe/selfcheck.py` (SelfCheck: preview → git worktree-копия → apply патча в песочнице → целевые pytest + typecheck фронта, verdict pass/fail с причинами, fail-closed, лимиты max_duration, метрики obs vibe.selfcheck.*), хук в `core/vibe/loop.py` (`get_vibe_loop` → `self_check=_default_self_check`; прямой VibeLoop() без self_check — обратная совместимость), `record_selfcheck` в run + journal, REST append `api/routes_vibe.py` (GET `/api/vibe/selfcheck/status`, mutating POST `/api/vibe/selfcheck/run`), UI VibeTab (кнопка «Self-check (песочница)» + чип verdict), `src/types/index.ts` (SelfCheck*), `tests/test_vibe_selfcheck.py` (10, инъекции worktree/launcher); CHANGELOG append (CRLF); версия НЕ повышена |
| LANE32-LLAMACPP | 29.11.2026 | Issue #162, ветка `vibe/lane32-llamacpp-r073-df2011` (draft PR): §8.2 R-073 OPEN→DONE — `core/providers/llamacpp.py` (start/stop/status/hot-swap llama-server, health `/v1/models`, chat `/v1/chat/completions`, VRAM-claims через ResourceGovernor, n_gpu_layers auto, SSRF local-only, регистрация в model_registry provider=llamacpp kind=local), регистрация `core/providers_profile.py` (LOCAL_PROVIDER_IDS/PORT_TO_PROVIDER 8090/профиль openai-compatible), `core/router/matrix.py` LOCAL_PROVIDERS + sync порт 8090, `agent_engine.py` (клиент/candidates/openai-style), `tests/test_llamacpp_provider.py` (15, fake HTTP + мок Popen), `docs/LLAMACPP.md`, `src/types/index.ts`; CHANGELOG append (CRLF); версия НЕ повышена (релиз позже) |
| LANE24-VOICE-INTENT | 29.11.2026 | Issue #154, ветка `vibe/lane24-voice-intent-r082-df2011` (draft PR): §8.4 R-082 OPEN→DONE — `core/voice/intent.py` (intent-слой: вход текст/STT → parse → {intent, entities, confidence, capability, params} → run через Capability Gateway R-018; парсинг локальной моделью из registry по task=chat (`router.matrix.lookup({'kind':'chat','allow_cloud': False})` → `engine.run_task`), облако только opt-in (ADR-09); fail-closed: unknown intent → clarify без действия, capability вне registry → блокировка; WRITE/CRITICAL → confirmation_required single-use token как R-087; entities → whitelist PARAM_KEYS → params, Gateway валидирует по schema; OBS-01 `voice.intent.*` + journal kind=intent/intent_run с correlation_id), экспорт в `core/voice/__init__.py`, REST `api/routes_voice.py` (`POST /api/voice/intent/parse` read-only dry-run + `POST /api/voice/intent/run` mutating с origin-guard и confirm для WRITE), `src/types/index.ts` (VoiceIntent*), `tests/test_voice_intent.py` (24), `docs/VOICE.md` секция intent; CHANGELOG append (CRLF); версия НЕ повышена (релизер) |
| LANE25-VOICE-DIALOG | 29.11.2026 | Issue #155, ветка `vibe/lane25-voice-dialog-r084-df2011` (draft PR): R-084 (VOICE-05, P3→P2) OPEN→DONE — `core/voice/wakeword.py` (новый: wake word engine, openWakeWord lazy, строго opt-in ВЫКЛ по умолчанию, available=false с причиной при отсутствии пакета/модели, threshold+refractory, vram_gb из каталога), `core/voice/channel.py` (barge-in в MicChannel + `DialogSession`: сессия поверх R-081..R-083, несколько реплик без PTT с таймаутом молчания, VRAM-claims consumer 'voice' через ResourceGovernor R-071 с downgrade на small/vram_exhausted, idle_unload release claims), `api/routes_voice_session.py` (новый, +1 структура в `api/__init__.py` ALL_ROUTERS: GET session/state + session/wakeword, POST start/stop/push/interrupt/playback/config под origin-guard), UI VoiceTab (wake word toggle, barge-in индикатор, сессия) + `src/types/index.ts`/`src/services/voice.ts` (append), `tests/test_voice_dialog.py` (16, фейки без моделей); docs/VOICE.md секция lane25; CHANGELOG append (CRLF); версия НЕ повышена (запрещено issue) |
| LANE27-OFFLINE-VOICE | 29.11.2026 | Issue #157, ветка `vibe/lane27-offline-voice-r107-r108-df2011` (draft PR): §9.1 R-107/R-108 PLANNED→DONE — локальные voice-модели в `data/voice/models/` (gitignored): `core/voice/local_models.py` (каталог/кэш, download через huggingface_hub или HTTPS по URL каталога с SSRF-gate `_url_ok`, прогресс `progress_snapshot()`), `core/voice/asr_local.py` (R-107: провайдер `local:<tier>`, faster-whisper из локального каталога, VRAM-aware `pick_local_tier` + LRU-eviction, `local_model_missing` → fallback), `core/voice/tts_local.py` (R-108: `local:piper`, голос из каталога, clamp скорости, VRAM/CPU `use_cuda`, cloud — только opt-in ADR-09), интеграция в канал `core/voice/asr.py`/`tts.py` (`provider='local:...'`, `provider_fallback`), REST `api/routes_voice_local.py` (+1 строка `ALL_ROUTERS`; read-only `GET /api/voice/local/status|models`, mutating origin-guard `POST /api/voice/local/download`), `tests/test_voice_local.py` (моки, без сети), `docs/VOICE_LOCAL.md`, `src/types/index.ts` (append); ROADMAP §9.1 R-107/R-108 → DONE; CHANGELOG append (CRLF); version НЕ повышена (владелец релиза); CI green (pytest без тяжёлых зависимостей — faster-whisper/piper опциональны, импорт ленивый, fallback) |
| LANE28-MODEL-MGMT | 29.11.2026 | Issue #158, ветка `vibe/lane28-model-mgmt-r095-r097-r098-df2011` (draft PR): §9.1 R-095/R-097/R-098 OPEN→DONE — новый пакет `core/models/` (`manager.py` R-095: GGUF download через huggingface_hub lazy + прогресс/отмена, кэш `data/models/cache/`, delete, импорт в Ollama `/api/create`; state `data/models/manager.json` envelope STORAGE_CONTRACT §8.1 owner `core/models/manager` fail-closed), `bench.py` R-097 (tok/s+TTFT на детерминированных fixtures `data/models/bench/fixtures.json` в git, история `bench/history.json` envelope cap 200, метрики OBS-01 `models.bench.*`), `vram_advisor.py` R-098 (n_gpu_layers под free VRAM−reserve−claims R-071 + размер/контекст, эвристика+замер, unsupported≠0 → fail-open -1); `core/model_registry.py` (+EXTRA_LOCAL_KINDS llamacpp, upsert kind/file, stats.with_file); REST `api/routes_providers.py` append (`GET /api/models/manager[/jobs]`, `GET /api/models/bench`, `GET /api/models/advisor`, mutating origin-guard SEC-01 `POST /api/models/manager/{download,import-ollama,cancel,delete}`, `POST /api/models/bench/run`, `POST /api/models/advisor/recommend`; HF-токен только в Authorization, не в state/логах SEC-02); UI `ModelsTab.tsx` (ManagerPanel/BenchPanel/AdvisorPanel) + `src/types/index.ts`; `.gitignore` (cache/, manager.json, bench/history.json) + `data/models/README.md`; docs/ROUTER.md §12 + OBSERVABILITY.md (models.*); тесты `tests/test_model_manager.py` + `tests/test_model_bench.py` + `tests/test_vram_advisor.py` (23); ROADMAP §9.1 → DONE; CHANGELOG append (CRLF); версия НЕ повышена (релиз после merge — владелец релиза) |
| LANE29-PRIVACY | 29.11.2026 | Issue #159, ветка `vibe/lane29-privacy-r099-df2011` (draft PR): §9.1 R-099 PLANNED→DONE — глобальный privacy_mode: fail-closed запрет внешних вызовов (failover cloud hops вне цепочки/блокируются ДО сети, MCP external non-loopback, исходящие URL только loopback) + redaction секретов всегда (SEC-02); новые `core/privacy.py` (envelope `data/privacy/state.json`, owner privacy, fail-closed unknown schema, journal), `api/routes_privacy.py` (`GET /api/privacy/status|journal`, `POST /api/privacy/mode` origin-guard; регистрация в `api/__init__.py`), append-хуки `core/router/failover.py` + `core/mcp/transports.py`, UI `src/components/layout/PrivacyBadge.tsx` + 1 строка в Header + `PrivacyStatus` в `src/types/index.ts`, `tests/test_privacy_mode.py` (18), `docs/PRIVACY.md`, `data/privacy/README.md` + `.gitignore`; ROADMAP §9.1 R-099 → DONE; CHANGELOG append (CRLF); версия НЕ повышена |
| LANE30-CONTEXT | 29.11.2026 | Issue #160, ветка `vibe/lane30-context-r113-df2011` (draft PR): §9.1 R-113 PLANNED→DONE — кураторский контекст (в промпт только нужные файлы/доки): новый `core/context.py` (профили `minimal`/`roadmap-work`(default)/`debug`/`voice`, скоринг по query, лимит max_tokens clamp 512..32768, усечение по приоритету продуктовые доки → код → остальное, RAG-hook под R-115 — только подбор файлов через `set_ranker`/lazy `core.rag`), новый `api/routes_context.py` (+1 строка в `api/__init__.py` ALL_ROUTERS, append; read-only `GET /api/context(/profiles|/current|/preview|/build)`, mutating `POST /api/context/profile` под origin-guard SEC-01; allowlist чтения: safe_path + без data/secrets и критичных конфигов, symlink/reparse пропускаем), `src/types/index.ts` (append: ContextProfileInfo/ContextFileEntry/ContextPreview/... ), `tests/test_context_profiles.py` (18: unit + e2e REST, origin-guard 403 без Origin), `docs/CONTEXT.md` (новый); agent_engine НЕ трогаем — слой поверх, интеграция только через публичные read-функции `core.context.build_context/preview`; ROADMAP §9.1 R-113 → DONE; CHANGELOG append (CRLF); версия НЕ повышена (запрещена задачей lane30 — релиз после merge волны 6, владелец) |
| LANE31-RAG-DOCS | 29.11.2026 | Issue #161, ветка `vibe/lane31-rag-docs-r115-df2011` (draft PR): §9.1 R-115 PLANNED→DONE — локальный RAG по документации проекта (embeddings-индекс): `core/rag/` (`embed.py` — локальная embed-модель из model registry по purpose/имени 'embed' + Ollama `/api/embed`, ленивая загрузка, без внешних вызовов ADR-09; `index.py` — индексация `*.md` корня + `docs/` как в `/api/docs/list`, чанкинг по абзацам, индекс `data/rag/index.json` — STORAGE_CONTRACT envelope, gitignored, reindex идемпотентен по sha256; `search.py` — top-k cosine), REST `api/routes_rag.py` (`GET /api/rag/status`, read-only `POST /api/rag/search`, mutating `POST /api/rag/reindex` + origin-guard SEC-01) + append в `api/__init__.py`, `tests/test_rag_docs.py` (mock-embeddings, временная docs-папка), `docs/RAG.md`, `.gitignore` (`data/rag/`), `src/types/index.ts` (RAG-типы); CHANGELOG append (CRLF); версия НЕ повышена (владелец мерджит) |
| LANE33-DOCTOR-E2E | 29.11.2026 | Issue #163, ветка `vibe/lane33-doctor-e2e-r127-r131-df2011` (draft PR): §9.2 R-127/R-131 BACKLOG→DONE — R-127 (OPS-01): `core/doctor.py` (строго read-only диагностика: python/node/git/ollama, порты 8080/5173, os.access на data/, размер dist/, диск, git-ветка, deps, версия; overall ok/warn/error + per-check рекомендации; бюджет ≤15 мин, таймауты subprocess ≤5 с/HTTP ≤2 с/socket ≤0.5 с) + read-only `GET /api/doctor` (`api/routes_doctor.py` + регистрация в `api/__init__.py` ALL_ROUTERS, кэш 5 с, no-store, OBS `api.doctor`) + CLI `python -m core.doctor --json`; R-131 (E2E-01): `tests/test_e2e_typical_tasks.py` — 20 типовых задач через REST (TestClient без nicegui, loopback-shim): version/status/doctor, docs/list + md read, patches list/stats/progress, plugins list/catalog/diagnostics/health, repos.status+diagnostics на fake-git-репо (install/enable/exec с loopback-Origin), screen status, screen-auto status, updates state/overview, agents capabilities, security audit + obs metrics; метрика ≥90% (18/20), skipif без ollama-пакета/git; `tests/test_doctor.py` (11: схема отчёта, обязательные проверки, read-only гарантия через снапшот tmp-ФС, REST, CLI); `src/types/index.ts` (DoctorCheck/DoctorReport/DoctorStatus); `docs/OPERATIONS.md` §7; CHANGELOG append (CRLF); версия НЕ повышена (владелец релиза) |
| LANE39-AUDIT-HARDENING | 29.11.2026 | ветка `vibe/audit-hardening-044417` (draft PR): архитектурный аудит + харднинг — LINT-01 pyflakes-gate (`tests/test_lint_gate.py`; pyflakes в requirements-dev.txt + CI engine/integration), dead-code cleanup (неиспользуемые импорты/локалы: agent_engine.py, api/*, core/{memory,models,plugins,providers_profile,router,sandbox,screen,vibe,voice}, main.py, setup_rollback.py, launcher_supervisor.py; side-effect-вызовы сохранены), docs-дрейф шапок версий README/ARCHITECTURE/USER_GUIDE 3.19.27→3.19.30 по `version.py`; версия НЕ повышена (владелец релиза); pytest green, pyflakes-gate чист, frontend test/typecheck/build green |
| RELEASE-4.0.1 | 30.11.2026 | v4.0.1: owner decisions (§12.3 п.1 `GET /api/providers/availability` — cloud ключи bool+квоты, local_engines + llamacpp modes; п.2 RU-only voice `language=ru` clamp; §12.5 R-073 llamacpp `engine_modes`) — `api/routes_providers.py`, `core/providers/llamacpp.py`, `core/voice/store.py` + `api/routes_voice.py`; `tests/test_owner_decisions.py` (4); PR #186 (LINT-01 pyflakes-gate + dead-code cleanup, 24 файла); bump version.py+package.json+package-lock.json → 4.0.1; DOD_AUDIT regenerated |
| DOC-ACTUAL-401 | 30.11.2026 | Актуализация документации под v4.0.1: README/ARCHITECTURE/USER_GUIDE/NEW_FEATURES/HANDOFF → 4.0.1 Vision (PR #10–#195, патчи 144–176, 1537 тестов (1534 passed, 3 skipped)); ROADMAP_CONSOLIDATED ред. 1.1 + новый §9.4 (план v4.1+, R-171..R-182) + эта запись; ROADMAP_ARCHIVE §9.3 → PRIORITIZED; ROADMAP.md — deprecation-notice (R-168); CHANGELOG секция v4.0.1 (CRLF); DOD_AUDIT follow-up; проверки test_docs_hygiene/test_dod_audit/test_docs_list/test_docs_api green |
| WAVE9-LANE50-R175 | 30.11.2026 | Issue #199 → PR #208 (merge `8374f3c`, CI green 7/7): §9.4 R-175 DOC-DRIFT-GATE DONE — `tests/test_docs_version_sync.py` (CI-gate: version-бейдж в шапках README/ARCHITECTURE/USER_GUIDE/NEW_FEATURES/HANDOFF vs `version.py`; fail-closed; 10 тестов incl. negative) |
| WAVE9-LANE49-R172 | 30.11.2026 | Issue #198 → PR #210 (merge `3fe03c2`, CI green 7/7): §9.4 R-172 ROUTER-PROFILES DONE — `core/router/profiles.py` (3 пресета private/balanced/vibe_coding) + `GET /api/router/profiles` (read-only) + `POST /api/router/profile/select` (origin-guard + single-use WRITE token TTL 15 мин, atomic write `data/router/policy.json`, hot-reload по mtime) + matrix soft-preference `local.coder` + `profile` в trace + select в RouterTab; тесты `tests/test_lane49_router_profiles.py` (10) |
| WAVE9-LANE48-R171 | 30.11.2026 | Issue #197 → PR #218 (merge `2763ca9`, CI green 7/7): §9.4 R-171 QUOTA-LEDGER DONE — `core/quota/ledger.py` (SQLite `data/quota/ledger.db`, окна minute/day/week, hard-stop из settings, cooldown после 429, corrupt БД → UNAVAILABLE fail-closed) + `api/routes_quota.py` (GET summary/ledger read-only; POST reset — origin-guard + single-use token) + запись usage из failover и /api/task(+stream) + matrix skip `why=ledger:*` + CLI `drmaicu usage --csv` + QuotaLedgerPanel в ProvidersTab; тесты `tests/test_lane48_quota_ledger.py` (23) |
| WAVE9-LANE52-R180 | 30.11.2026 | Issue #201 → PR #207 (merge `a875f2e`, CI green 7/7): §9.4 R-180 REAUDIT-GATE DONE — `tests/test_dod_audit.py` append (+115, 6 новых тестов): CI-gate свежести §13/DOD_AUDIT (RELEASE-<VERSION> из version.py, даты DD.MM.YYYY + refs у LANE-строк, покрытие в DOD_AUDIT, негативные кейсы, fail-closed) |
| WAVE9-LANE51-R179 | 30.11.2026 | Issue #200 → PR #213 (merge `8a0d83b`, CI green 7/7): §9.4 R-179 OBS-DASHBOARD DONE — `core/obs_summary.py` (read-only summary: домены R-121..R-126 + vibe R-094 + alerts R-123 + quotas R-171; deep-redaction SEC-02; fail-closed UNAVAILABLE, HTTP 200) + `GET /api/obs/summary` (read-only) + ObsSummaryPanel в PanelTab; тесты `tests/test_lane51_obs_summary.py` (9) |
| WAVE9-LANE54-R174 | 30.11.2026 | Issue #203 → PR #212 (merge `53979ac`, CI green 8/8): §9.4 R-174 E2E-REGRESSION DONE — `tests/test_e2e_regression.py` (10 fail-closed e2e-сценариев по всем доменам через REST-wiring + финальный 10/10; fake-бэкенды, без секретов) + отдельный CI-job `e2e-regression` в `.github/workflows/ci.yml` (skip на docs-only) |
| WAVE9-LANE53-R173 | 30.11.2026 | Issue #202 → PR #216 (merge `93e6bfa`, CI green 7/7): §9.4 R-173 TASK-BENCH DONE — `data/bench/tasks.json` (20 file-based задач, schema_version 1, threshold 0.9) + `core/vibe/bench.py` (per-task временный git worktree, local-only router, self-check R-092, cleanup в finally, без записи в репо; fail-closed; метрики bench.* + alert <0.9) + CLI dry-run/`--run`; тесты `tests/test_lane53_task_bench.py` (17) |
| WAVE9-LANE55-R176 | 30.11.2026 | Issue #204 → PR #217 (merge `aeff29a`, CI green 7/7): §9.4 R-176 SCREEN-STAB DONE — `core/screen/`: UIA-first (+select/expand/scroll через Capability Gateway WRITE+token), `uia_audit.py` bbox-refined resolve, VLM-tier local-first (cloud opt-in), `bench.py` (8 fake-screen сценариев, success_rate/uia_first_share, envelope-отчёт), domain status с targets (≥0.80 / ≥0.50); guardrails fail-closed сохранён; тесты `tests/test_lane55_screen_stab.py` + `test_screen_uia_actions.py` (58) |
| WAVE9-LANE56-R177 | 30.11.2026 | Issue #205 → PR #211 (merge `45536c3`, CI green 7/7): §9.4 R-177 VOICE-QUALITY DONE — RU-bench локального голоса: `data/voice/bench/ru_phrases.json` (~50 RU-фраз) + `core/voice/bench.py` (ASR WER по edit-distance ≤ 0.06, TTS p50/p95 ≤ 800 ms; envelope-история history.json; метрики voice.bench.* + алерты в /api/obs/alerts) + `GET /api/voice/bench` read-only + `POST /api/voice/bench/run` (origin-guard, fail-closed 503 local_model_missing); тесты `tests/test_lane56_voice_bench.py` (9) |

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
