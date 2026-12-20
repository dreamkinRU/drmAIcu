# drmAIcu — Отчёт о проекте: возможности, план и ветки развития

**Снимок фактов: 20.12.2026** · Базовая версия в `main`: **v4.1.16 Vision** · Источники: `README.md`, `docs/ROADMAP_CONSOLIDATED.md`, `docs/HANDOFF.md`, `docs/CHANGELOG.md`, GitHub PR #239–#415 · Этот файл — снимок для человека, живой план по-прежнему `docs/ROADMAP_CONSOLIDATED.md`.

## 1. Что работает сейчас

![Карта текущих возможностей drmAIcu v4.1.16](report-assets/capabilities.svg)

| Домен | Статус | Ключевые возможности |
|---|---|---|
| AI-движок, роутер, провайдеры | ✅ DONE | Local-first: Ollama, llama.cpp (external/embedded), LM Studio, Strata, Bionic; облако (Groq, OpenRouter, Together, HF, Gemini) — только opt-in fallback (ADR-09/ADR-16); единый Inference Router с политиками в `data/router/policy.json`, no-cloud toggle; Fast/Judge режимы, vibe-pipeline (N вариантов → self-check → judge); SSE-стриминг с телеметрией (tok/s, TTFT); Local Model Manager (GGUF, bench, VRAM-оффлоад) |
| Безопасность и движок патчей | ✅ DONE | PATCHMASTER: crash-recoverable multi-file транзакции, TX_LOCK, детект устаревшего кода (`expected_sha`), песочница путей, байтовый SHA-256; deny-by-default для permissions (R-147); single-use confirmation tokens (TTL 15 мин); screen guardrails + UIA-first + READ-контекст с redaction; fail-closed TS/JS валидация |
| Голос и экран | ✅ DONE | Локальный голос RU-only: ASR faster-whisper + TTS Piper из `data/voice/models/`, VRAM-aware tier; системный mute микрофона (PnP + HKCU ConsentStore); computer use: UIA-first действия, whitelist/blacklist окон, блок injection в UAC/Credential UI |
| Память, RAG, наблюдаемость | ✅ DONE | Долговременная память (jsonl, `/api/memory/*`), RAG по `docs/`; vibe-пресеты; obs-алерты; Quota Ledger (SQLite, волна 9, R-171); obs-dashboard (R-179) |
| Управление проектом | ✅ DONE | Git-плагин Репозитория (status/diff/commit/push/pull --rebase/sync) через Capability Gateway; Update Manager (трёхэтапный, OTP merge-gate); автообнаружение патчей; умная очистка файлов с архивом; мониторинг RAM/VRAM в подвале |
| Качество и процесс | ✅ DONE | 2000+ тестов (baseline 5.0.0: 2028 passed), CI: pytest на Ubuntu + Windows, typecheck/build frontend; pyflakes-gate (LINT-01); DoD-аудит (R-137..R-146); CI-gates: version-sync, docs drift, deps audit |

## 2. Ветки развития продукта

![Дорожная карта версий drmAIcu](report-assets/roadmap.svg)

### main — v4.1.16 Vision (текущий релиз)
- Состояние на 20.12.2026: `version.py` = `4.1.16` (03.12.2026, PR #279–#282), после отката PR #415.
- Сюда входят все finished-направления Vision 4.x: фазы A–E (R-001..R-065), волны 5–9 (включая R-171..R-180: quota ledger, router-профили, task-bench, e2e-regression, doc-drift gate, voice-quality, memory-persona, obs-dashboard), Marketplace v2 (R-181, PR #239/#240).

### archive/5.x — реализованная, но откаченная линия 5.0–5.2
- **Факт:** линия 5.0.0 architecture rework была полностью закодирована: ~410 коммитов, PR #411 (chain base: UI эталон + stage plan), #412 (5.1: security/persistence hardening SEC-006/007), #413 (5.2: kernel wiring RunContext + BoundedStreamQueue), плюс волны 11–20 (R-184..R-202, включая confirmation tokens для деструктивных route'ов).
- **Решение владельца:** PR #415 (merged 09.12.2026) откатил содержимое `main` байт-в-байт к v4.1.16 без переписывания истории. Вся работа 5.x сохранена в ветке [`archive/5.x`](https://github.com/dreamkinRU/drmAIcu/tree/archive/5.x); восстановление в будущем — merge этой ветки.
- **Содержимое 5.x:** новый kernel `core/kernel/` (RunContext/CancellationToken, BoundedStreamQueue с backpressure), единый `RequestSecurityPolicy` в `api/shared.py`, Windows sandbox native API, atomic writer, secrets hardening, UI эталон `docs/ui-mockups/5.0.0/reference/`, baseline `docs/BASELINE_5.0.0.md` (2028 passed / 3 skipped).
- Linux sandbox для 5.0.0 был явно OUT OF SCOPE (Windows-only фокус).

### v6.0 Visual — заморожено на этапе документации
- PR #414 (docs(6.0): Visual Architecture) **закрыт без merge**: зафиксированы только документы — envisioned стек React/TS/Rust/Tauri 2, Skin Engine, DnD, Performance Inspector, Visual Auditor, план V6-VIS-01..08; роль Product Manager и отдельный визуальный исполнитель `drmAgentVisual` — в дальнем backlog. Реализация UI не начата, AI/LLM в редакторе исключены решением владельца.

### DEFERRED (осознанно не планируем)
- **R-182 / ADR-08** — edge/remote-режим и большой rewrite: отложено до review Phase E.
- **ADR-06** — GitHub App / PR-Issues manager: отклонено владельцем, не предлагать заново.
- **ADR-07** — автопубликация плагинов в marketplace: вне v1.0, требует отдельного решения.

## 3. Планируемые улучшения (открытый фронт работ)

| Задача | Статус | Куда |
|---|---|---|
| R-183 CLOUD-QUOTA-FAILOVER (ADR-16): трекинг day/week лимитов free-tier облачных провайдеров, daily cost cap, failover local → cloud free → cloud paid (только opt-in) | OPEN, issue #231, волна 10 | main (v4.1+) |
| Открытые PR: #401 fix(launcher) nm-cache integrity, #396 (draft) кнопка «Залить» с 3 режимами push, #402 (draft) repos.discard | OPEN / DRAFT | main |
| Остаток stage-плана 5.0.0 (stage 2 security/persistence, 5 platform tests, 6 UI, 7 cutover → version 5.0.0) | заморожен вместе с линией 5.x | archive/5.x |
| v6.0 Visual: реализация по документации PR #414 | PAUSED, ждёт решения владельца | новая линия |
| Открытые owner-вопросы §12.4 ROADMAP_CONSOLIDATED (5 рекомендаций chatgpt, не утверждённых) | OPEN | планирование |

Рекомендуемый порядок (из §9.4 ROADMAP_CONSOLIDATED, с поправкой на откат 5.x): довести до релиза открытые PR (#401, #396, #402) → R-183 (блокер снят решением владельца 01.12.2026, issue #230) → по мере надобности вернуть линию 5.x merge'ом `archive/5.x`.

## 4. Как читать планы дальше
- Живой план и статусы R-ID: `docs/ROADMAP_CONSOLIDATED.md` (§9.4 — план v4.1+, §13 — журнал append-only).
- История и правила передачи работы: `docs/HANDOFF.md`.
- Закрытые фазы: `docs/ROADMAP_ARCHIVE.md`.
- Полная история релизов: `docs/CHANGELOG.md`.
