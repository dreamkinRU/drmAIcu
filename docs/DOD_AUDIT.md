# DoD-аудит (R-137..R-146) — lane47, issue #193

Дата: 30.11.2026 (обновлено после v4.0.0). Источник: `docs/ROADMAP_CONSOLIDATED.md` §13 (журнал, append-only) + `tests/`. Аудит read-only: пробелы фиксируем, не закрываем (follow-up — отдельными issue, новые R-ID только с пометкой BACKLOG).

## 10 полей DoD (§10.2 ROADMAP_CONSOLIDATED) — R-137..R-146

| R-ID | Поле | Что проверяем |
|---|---|---|
| R-137 | Problem | что решаем — в issue/PR |
| R-138 | Scope | что входит/не входит — в issue/PR |
| R-139 | Dependencies | зависимости — в PR/код |
| R-140 | Security | проверки: origin-guard, redaction, deny-by-default — в PR/тестах |
| R-141 | Acceptance Criteria | проверяемые критерии — в тестах |
| R-142 | Tests | unit/integration/regression/security — tests/test_lane*.py |
| R-143 | Observability | метрики/события OBS-01 — core/obs |
| R-144 | Failure Modes | fail-closed ветки — в коде/тестах |
| R-145 | Rollback | откат — rev-бэкапы/ветка до merge |
| R-146 | User Approval | WRITE/CRITICAL → confirmation token — gateway |

## Матрица по lane (§13 journals / journal.jsonl, сгенерировано)

| Lane | Дата | Issue | PR | R-IDs | Тесты |
|---|---|---|---|---|---|
| LANE-A-CI-00 | 28.11.2026 | — | — | R-026 | — |
| LANE-B-UPD-02/03 | 28.11.2026 | — | 87 | R-002, R-003 | — |
| LANE-B-PATCH-01/02 | 28.11.2026 | — | 91 | R-009, R-010 | — |
| LANE-C-STORE-FILE | 28.11.2026 | — | — | R-012, R-013 | — |
| LANE-C-GIT-SYNC | 28.11.2026 | — | — | R-007 | — |
| LANE-C-SEC | 28.11.2026 | — | — | R-014, R-015 | — |
| LANE-A-PLUG-01 | 28.11.2026 | — | — | R-016 | — |
| LANE-A-AI-01 | 28.11.2026 | — | — | R-018 | — |
| LANE-A-AI-04 | 28.11.2026 | — | — | R-021 | — |
| LANE2-CI-OPS | 28.11.2026 | — | — | R-028, R-029, R-030 | — |
| LANE2-UX | 28.11.2026 | — | — | R-004, R-008, R-022, R-023 | — |
| LANE2-AI-PLUG-OBS-DOC | 28.11.2026 | 96 | — | R-017, R-019, R-020, R-024, R-031, R-032 | — |
| LANE3-VOICE | 28.11.2026 | 102 | — | R-033, R-037, R-033, R-037, R-037 | — |
| LANE3-MCP | 28.11.2026 | 101 | — | R-042, R-045, R-018 | — |
| LANE3-SKILL | 28.11.2026 | 100 | — | R-038, R-041 | — |
| LANE4-SCREEN-CAP | 28.11.2026 | 106 | — | R-046, R-047, R-046, R-047 | — |
| LANE4-SCREEN-AUTO | 28.11.2026 | 107 | — | R-048, R-049, R-018, R-048, R-049 | — |
| LANE4-ROUTER | 28.11.2026 | 108 | — | R-050, R-051, R-052, R-053 | — |
| LANE4-FAILOVER | 28.11.2026 | 109 | — | R-052, R-053, R-052, R-053 | — |
| LANE4-VIBE | 28.11.2026 | 110 | — | R-054, R-056, R-054, R-056 | — |
| LANE5-SANDBOX | 28.11.2026 | 116 | — | R-060, R-061, R-018, R-060, R-061 | — |
| LANE6-COUNCIL | 28.11.2026 | 117 | — | R-057, R-059, R-057, R-059 | — |
| LANE7-LOOPS | 28.11.2026 | 118 | — | R-058 | — |
| LANE8-MKT | 28.11.2026 | 119 | — | R-062, R-063, R-065, R-064 | — |
| LANE11-UPD07 | 28.11.2026 | 126 | — | R-162, R-162 | — |
| LANE12-SKILL2 | 29.11.2026 | 127 | — | R-074, R-075, R-018, R-074, R-075 | — |
| LANE13-MCP2 | 28.11.2026 | 128 | — | R-077, R-078, R-077, R-078 | — |
| LANE9-AUTO | 29.11.2026 | 124 | — | R-064, R-057, R-058, R-018, R-064, R-064 | — |
| LANE14-SKILL-IMPORT | 29.11.2026 | 134 | — | R-076, R-067, R-076, R-067 | — |
| LANE15-MCP-SERVER | 29.11.2026 | 135 | — | R-079, R-079 | — |
| LANE16-VOICE | 29.11.2026 | 136 | — | R-080, R-081, R-083, R-037 | — |
| LANE18-SCREEN-UIA | 29.11.2026 | 138 | — | R-085, R-086 | — |
| LANE17-LOCAL-CORE | 29.11.2026 | 137 | — | R-069, R-072, R-070, R-071, R-072 | — |
| LANE21-ROUTER-TASK | 29.11.2026 | 146 | — | R-093, R-094, R-093, R-086, R-094 | — |
| LANE19-QUOTA-AUDIT | 29.11.2026 | 144 | — | R-090 | — |
| LANE20-FALLBACK-CHAIN | 29.11.2026 | 145 | — | R-091, R-091 | — |
| LANE23-SCREEN-GUARD | 29.11.2026 | 148 | — | R-088, R-089, R-089, R-088, R-089 | — |
| LANE22-SCREEN-UIA2 | 29.11.2026 | 147 | — | R-087, R-018 | — |
| LANE38-DOMAINS-B | 29.11.2026 | 180 | — | R-119, R-122, R-123, R-119, R-122, R-123 | — |
| LANE43-MCP | 29.11.2026 | 191 | 195 | R-121 | — |
| LANE44-VOICE | 29.11.2026 | 190 | 195 | R-124, R-134 | — |
| LANE45-DESK | 29.11.2026 | 192 | 195 | R-125, R-135 | — |
| LANE46-AUTONOMY-SEC | 29.11.2026 | 194 | 195 | R-126, R-136, R-147, R-147 | — |
| LANE47-DOD-AUDIT | 29.11.2026 | 193 | 195 | R-137, R-146 | — |
| LANE37-DOMAINS-A | 29.11.2026 | 179 | — | R-117, R-118, R-120, R-117, R-118, R-120 | — |
| LANE36-VIBE-PIPELINE | 29.11.2026 | 178 | — | R-111 | — |
| LANE34-ROUTER-UNIFIED | 29.11.2026 | 176 | — | R-096 | — |
| LANE26-VIBE-SELFCHECK | 29.11.2026 | 156 | — | R-092 | — |
| LANE32-LLAMACPP | 29.11.2026 | 162 | — | R-073 | — |
| LANE24-VOICE-INTENT | 29.11.2026 | 154 | — | R-082, R-018, R-087 | — |
| LANE25-VOICE-DIALOG | 29.11.2026 | 155 | — | R-084, R-081, R-083, R-071 | — |
| LANE27-OFFLINE-VOICE | 29.11.2026 | 157 | — | R-107, R-108, R-107, R-108 | — |
| LANE28-MODEL-MGMT | 29.11.2026 | 158 | — | R-095, R-097, R-098, R-095, R-097, R-098, R-071 | — |
| LANE29-PRIVACY | 29.11.2026 | 159 | — | R-099 | — |
| LANE30-CONTEXT | 29.11.2026 | 160 | — | R-113, R-115 | — |
| LANE31-RAG-DOCS | 29.11.2026 | 161 | — | R-115 | — |
| LANE33-DOCTOR-E2E | 29.11.2026 | 163 | — | R-127, R-131, R-127, R-131 | — |
| LANE39-AUDIT-HARDENING | 29.11.2026 | — | — | — | — |

## Пробелы / follow-up

- PR-ссылки у части старых lane заданы диапазоном (например `PR #182–#185`) — норма для релизных строк; у LANE-строк один PR на lane (или ссылка на ветку `vibe/...`).
- lane без `tests/test_laneNN*` файла (отмечены `—`) — либо docs-only lane, либо тесты под другим именем; follow-up при необходимости.
- Вне аудита: `docs/ROADMAP_ARCHIVE.md` §9.3 (R-148..R-161) и §12 открытые вопросы — решения владельца зафиксированы 30.11.2026 (см. §12.3 note + §13 OWNER-DECISIONS).
- 30.11.2026 (v4.0.1): owner-вопросы §12.3/§12.4/§12.5 закрыты (запись OWNER-DECISIONS в §13 ROADMAP_CONSOLIDATED; `tests/test_owner_decisions.py`); остаток R-148..R-161 (ROADMAP_ARCHIVE §9.3) приоритизирован и разбит в план v4.1+ — ROADMAP_CONSOLIDATED §9.4 (R-171..R-182, по важности и скорости внедрения); документация актуализирована под v4.0.1 (CHANGELOG секция v4.0.1).
- 30.11.2026 (волна 9, §9.4): R-175 DOC-DRIFT-GATE DONE — lane50, issue #199 → PR #208 (merge `8374f3c`): `tests/test_docs_version_sync.py` (CI-gate версий шапок docs vs `version.py`, fail-closed, 10 тестов incl. negative).
- 30.11.2026 (волна 9, §9.4): R-172 ROUTER-PROFILES DONE — lane49, issue #198 → PR #210 (merge `3fe03c2`): `core/router/profiles.py` + `GET /api/router/profiles` + `POST /api/router/profile/select` (origin-guard + single-use WRITE token, atomic policy.json, hot-reload) + `tests/test_lane49_router_profiles.py` (10).
- 30.11.2026 (волна 9, §9.4): R-171 QUOTA-LEDGER DONE — lane48, issue #197 → PR #218 (merge `2763ca9`): `core/quota/ledger.py` (SQLite, fail-closed) + `api/routes_quota.py` (GET read-only; POST reset — origin-guard + token) + usage из failover/task + CLI `drmaicu usage` + `tests/test_lane48_quota_ledger.py` (23).
- 30.11.2026 (волна 9, §9.4): R-180 REAUDIT-GATE DONE — lane52, issue #201 → PR #207 (merge `a875f2e`): `tests/test_dod_audit.py` append — reaudit-gate §13/DOD_AUDIT (RELEASE-<VERSION>, даты, refs, fail-closed), 6 новых тестов.
- 30.11.2026 (волна 9, §9.4): R-179 OBS-DASHBOARD DONE — lane51, issue #200 → PR #213 (merge `8a0d83b`): `core/obs_summary.py` + `GET /api/obs/summary` (read-only) + `tests/test_lane51_obs_summary.py` (9).
- 30.11.2026 (волна 9, §9.4): R-174 E2E-REGRESSION DONE — lane54, issue #203 → PR #212 (merge `53979ac`): `tests/test_e2e_regression.py` (11 тестов) + CI-job `e2e-regression`.
- 30.11.2026 (волна 9, §9.4): R-173 TASK-BENCH DONE — lane53, issue #202 → PR #216 (merge `93e6bfa`): `data/bench/tasks.json` + `core/vibe/bench.py` (worktree-изоляция, fail-closed) + `tests/test_lane53_task_bench.py` (17).
- 30.11.2026 (волна 9, §9.4): R-176 SCREEN-STAB DONE — lane55, issue #204 → PR #217 (merge `aeff29a`): `core/screen/` (UIA-first + VLM local-first + bench + метрики; guardrails fail-closed) + `tests/test_lane55_screen_stab.py` (58).
- 30.11.2026 (волна 9, §9.4): R-177 VOICE-QUALITY DONE — lane56, issue #205 → PR #211 (merge `45536c3`): RU-bench (`data/voice/bench/` + `core/voice/bench.py` + `api/routes_voice_bench.py`, fail-closed) + `tests/test_lane56_voice_bench.py` (9).
- 30.11.2026 (волна 9, §9.4): R-178 MEMORY-PERSONA DONE — lane57, issue #206 → PR #215 (merge `021c314`): `core/memory/profiles.py` + TTL + REST (origin-guard + WRITE token) + `tests/test_lane57_memory_persona.py` (15). Волна 9 (R-171..R-180) ЗАКРЫТА: 10/10 DONE, все PR смержены, CI green.
