# ROADMAP ARCHIVE — выполненные задачи

Вынесено из `docs/ROADMAP_CONSOLIDATED.md` при ревью документации v3.19.21 (R-166): все завершённые фазы
(Phase A–E, R-001..R-065, кроме R-065 DEFERRED, плюс R-162) — здесь, verbatim. Актуальный план
(оставшиеся задачи §8–§9 и новые волны) — в `docs/ROADMAP_CONSOLIDATED.md`. История релизов — §13 там же.

---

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

---

## §9.3 Календарные оценки этапов 1–14 (вынесено из ROADMAP_CONSOLIDATED v3.19.27, triage: убрано из плана)

### 9.3 Этапы 1–14 и инженерные артефакты (источник: ROADMAP_claude.txt) — R-148..R-161 — PRIORITIZED 30.11.2026: разбит в дальнейший план v4.1+ (ROADMAP_CONSOLIDATED §9.4, новые ID R-171..R-182)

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
