# drmAIcu — История изменений

## v5.0.0 — 08.12.2026 (released) — Stage 7 cutover: revolution-through-evolution

- **5.0.0 CHAIN** (PR #411/#412/#413 merged): Stage 0 baseline + characterization; Stage 1 CI drift audit; Stage 3 kernel (`core/kernel/`: RunContext/CancellationToken, BoundedStreamQueue); Stage 4 RequestSecurityPolicy unification; Stage 2 SEC-006 (no raw params on disk/API) + SEC-007 (HMAC-SHA256 package signature, require_signature, signing_keys gitignored + path fix); Stage 5 sandbox runtime probe (honest PASS/UNAVAILABLE, windows-latest CI); Stage 6 waves status + RunMetrics in header; 5.2 kernel wiring into stream_task/_ollama_chat_fallback/stream_pipeline (bounded queue, cancellation, drop-on-full), providers/history extraction, targeted CI test selection, mtime-cache /api/md.
- **CUTOVER**: version.py/package.json/package-lock.json → 5.0.0; бейджи 5 доков → 5.0.0 (R-175); BASE_SHA → 591b5c7, BASE_PATCH=0; waves stage 7 → done.


- **RESTART-SLOW-STARTUP** (`launcher_supervisor.py`): окно готовности Core/UI было жёстким — 40 × 0.5 s = 20 s, после чего `_start_children_with_retry` убивал оба живых процесса и запускал их заново (до 3 попыток ≈ минута). На Windows с антивирусом и MEGA холодный старт не укладывался в 20 s — получалось «рестарт начинается через минуту» и панель, не успев подняться, уже гасилась. Теперь ожидание классифицирует старт: `dead` (процесс вышел) — быстрый retry, до `STARTUP_ATTEMPTS = 3` попыток; `hang` (жив, но молчит `HANG_TIMEOUT = 90 s`) — один разбор и явная ошибка, без трёх полных ожиданий подряд. Константы `PORTS`/`PROBE_TIMEOUT`/`READY_POLL`/`PROGRESS_EVERY`/`STARTUP_ATTEMPTS`/`HANG_TIMEOUT`/`STOP_TIMEOUT`/`RESPAWN_DELAY` вынесены наверх, `_wait_children_ready(timeout=None, poll=None, progress_every=None)` тестируется без реальных ожиданий.
- **WATCHDOG-VISIBLE** (`launcher_supervisor.py`): `_say()` пишет в окно watchdog тайминги — `started Core/UI (attempt 1/3)`, `still starting 10s {'8080': True, '5173': False}` каждые `PROGRESS_EVERY = 5 s`, `Core/UI ready in X.Xs {...}`, `restart requested by flag`, `Core/UI stopped in X.Xs`. Раньше окно молчало, и задержку нельзя было локализовать. Таймаут опроса порта снижен с 1 s до `PROBE_TIMEOUT = 0.5 s`, чтобы проба не растягивала цикл.
- **CORE-BIND-FIRST** (`main.py`): порт 8080 поднимается до прогрева движка — `get_engine()` ушёл в daemon-поток `core-warmup`, а первичный `load_models()` стал `ui.timer(0.1, ..., once=True)` вместо блокирующего `requests.get` к Ollama (timeout 5 s) перед `ui.run()`. Замер холодного старта до `GET /api/version` = 200: 3.5 s → 2.4 s (тот же хост, Ollama не запущен).
- **RESTART-VERIFY-DEADEND** (`core/updater/manager.py`): если проверка после перезапуска не проходит, journal оставался в `RESTART_REQUIRED` без `error_code`, а `check()`/`incoming()` навсегда отдавали `423 operation_incomplete`, `recover()` — `409 invalid_state`. Панель при этом показывала «требуется перезапуск» и «N коммитов не применено», оранжевая кнопка не применяла обновления, а перезапуск воспроизводил ту же ошибку (воспроизведено: state → RESTART_REQUIRED, check/incoming → 423, recover → 409). Теперь провал фиксируется как `error_code`/`restart_health_error`, `check()` снимает залипшую операцию в `FAILED` и архивирует её в history (так панель снова получает план), `recover()` принимает `RESTART_REQUIRED`, а `incoming()` при `behind=0` и `frontend_rebuild_required` лечит рассинхрон `dist/` пересборкой. Нечитаемый HEAD (MEGA/антивирус) считается транзиентом и не закрывает операцию.
- **RESTART-VERIFY-UI** (`src/components/updates/useUpdateWizard.ts`): для залипшего `RESTART_REQUIRED` (есть `error`) снова доступны «Проверить» и «Восстановить» — раньше состояние не входило ни в `canCheck`, ни в `canRecover`, и выхода из него в интерфейсе не было.
- **Тесты**: `tests/test_launcher_startup_guard.py` (9) — медленный, но живой старт не убивается и не перезапускается; exit дочернего процесса — быстрый retry с ограничением `STARTUP_ATTEMPTS`; зависание не раскручивается в три полных ожидания; прогресс пишется в stdout; `main.py` связывает порт раньше прогрева.

## v5.1.0 — 08.12.2026 (unreleased) — wave 11: close-out + agent cancel API

- **R-202 UPDATES TOKEN (волна 20)**: 12 деструктивных `/api/updates/*` требуют single-use token (409 → confirm → 403 при повторе); UI в useUpdateWizard через `callUpdateConfirmed`; audit ok=58, allowlist 91, gate зелёный.
- **R-199/R-200/R-201 SKILLS+VOICE+VIBE TOKEN (волна 19)**: `/api/skills/{name}/rollback`, `/api/voice/channel/reset`, `/api/voice/cloud-consent`, `/api/vibe/runs/{id}/cancel`, `/api/vibe/auto/kill` требуют single-use token; UI через `callWithConfirmation`; audit ok=46, allowlist 103, gate зелёный.
- **R-197/R-198 MODELS+MCP TOKEN (волна 18)**: `/api/models/registry/remove`, `/api/models/manager/cancel|delete`, `/api/mcp/servers/{sid}/restart` требуют single-use token; UI подтверждает через `callWithConfirmation`; audit ok=41, allowlist 108, gate зелёный.
- **R-195/R-196 PROJECT+SYSTEM TOKEN (волна 17)**: `/api/project/delete|rollback|cleanup-v2/apply` и `/api/system/restart` требуют single-use token; UI подтверждает через `callWithConfirmation`; audit ok=37, allowlist 112, gate зелёный.
- **R-194 PATCHES TOKEN (волна 16, security ratchet)**: `/api/patches/apply|delete|apply-all|rollback` требуют single-use confirmation token (409 `confirmation_required` → подтверждение → 403 при повторе); UI в usePatches через `callWithConfirmation`; audit allowlist 116, gate зелёный.
- **R-192/R-193 AUDIT V2 (волна 15)**: детектор `api_write_audit.py` ловит review_token/OTP/gateway (allowlist 121→116, gate ratchet зелёный); в панели аудита SandboxTab — фильтр «только без token».
- **R-189/R-190/R-191 WRITE-AUDIT (волна 14, security)**: gate `scripts/api_write_audit.py` — все mutating роуты классифицированы (token / allowlist-ratchet / missing=fail), CI step в version-sync; read-only `GET /api/security/write-audit`; UI-панель аудита в SandboxTab.
- **R-187/R-188 HEADER POPOVERS**: клик по `run-metrics` открывает историю последних 10 запусков (`/api/agents/runs`), клик по `wave-status` — список волн и этапов; i18n ru/en; кнопка `cancel-run` сохранена внутри бейджа.
- **R-186 CANCEL-RUN-UI**: кнопка ✕ (`data-testid="cancel-run"`) в шапке рядом с RunMetrics/WaveStatus — видна пока run активен (`GET /api/agents/run/active`); confirmation flow 409 → single-use token → `POST /api/agents/cancel`; i18n `header.cancelRun`/`header.cancelRunConfirm` (ru/en); tsc + vite build + ui-anchors green.
- **R-185 AGENT-CANCEL-API**: `POST /api/agents/cancel` — отмена активного run через `engine.last_run_context.cancellation` (origin-guard + single-use WRITE token TTL 15 мин; 409 confirmation_required / 403 confirmation_invalid); `api/routes_agents.py`, `data/agents/cancel_confirmations.json` (gitignored), `tests/test_wave11_cancel_api.py` (4 passed).
- **R-184 CLOSE-OUT**: R-181 (Marketplace v2, issue #232) и R-183 (cloud quota failover, issue #231) помечены DONE — код и тесты уже в main; записи в ROADMAP_JOURNAL.md, статус §9.7 в ROADMAP_CONSOLIDATED.md.

## v4.1.17 — 03.12.2026 (unreleased) — микрофонная диагностика в UI, merge PR сразу обновляет фронтенд, CI windows-only (PR #284, #285)

- **MIC-API-DIAG** (PR #284): тултип MicBadge показывает admin (да/нет/?) и последний code ответа mic-mute; во вкладке «Логи» — панель «Микрофон — диагностика API»: текущее состояние `GET /api/system/mic-power` и полный JSON последнего ответа `POST /api/system/mic-mute` (code, partial, reboot_required, device_disabled, pnp_error, devices); ответы хранятся в localStorage (`drmMicDiag`) с синкой между вкладками
- **DOMAIN-STATUS-COLLAPSE** (PR #284): панели доменов (Auto/MCP/Screen/Voice) — сырой статус скрыт за кнопкой «▸ Служебные данные»
- **MERGE-PR-AUTO-UI-BUILD** (PR #285): после «Влить PR» `merge_pr` сам считает diff и при frontend-изменениях запускает `npm run build` (панель подхватит новый dist через hot-swap, без рестарта); `restart_required` при изменениих .py/requirements.txt; ошибка сборки не ронет merge (`frontend_build_error`)
- **CI-WINDOWS-ONLY**: `.github/workflows/ci.yml` — все джобы на windows-latest (engine 10 шардов, integration, e2e-regression, frontend, change-scope); ubuntu-раннеры отключены; гейт-тесты `test_docs_hygiene.py`/`test_ci_gate.py` обновлены
- **Тесты**: test_update_versions.py +3 кейса (rebuild / skip+restart / build-fail); локально 35 passed (update_versions) + 105 passed (updater/UI/mic); tsc чист; npm run build ок

## v4.1.16 — 03.12.2026 — финал OTP-колокольчика + фиксы апдейтера (PR #279–#282)

- **OTP-BELL-POPOVER-FINAL** (PR #282): в main отсутствовал финал #273 (merge прошёл на промежуточном коммите) — cherry-pick: hover-поповер на 🔔 вместо модалки, `/api/otp/current` без plaintext, бейдж только `🔑 OTP <action>`, diag-строка в пустом поповере, guard-тест против регрессии
- **UPDATER-HEADER-BEHIND** (PR #279): `updateAvailable` в шапке учитывает `behind.count > 0` — PR без релиз-бампа снова видны как обновление; toast key'ится по sha головы
- **FRONTEND-DIST-RESYNC** (PR #281): `ResyncStaticFiles` hot-swap снапшота dist/ после `npm run build` (со стабильностью в 2 проверки) — новый UI доезжает без рестарта процесса 5173
- **MERGED-PRS-ROBUST** (PR #282): `_merged_prs()` больше не роняет read-only `overview()`/`versions()` (except Exception → [])
- **MERGED-PRS-UI** (PR #280): секция «Залитые PR» в мастере обновлений из merge-коммитов origin/main
- **RELEASE**: version.py/package.json/package-lock.json (root + packages[""]) → 4.1.16; бейджи 5 доков → 4.1.16 (R-175); ROADMAP_CONSOLIDATED §13 RELEASE-4.1.16; CHANGELOG §v4.1.16 (CRLF)

## v4.1.15 — 03.12.2026 — OTP-флоу агентов + UI мастера обновлений (PR #272–#276)

- **OTP-REQUEST-GATE** (PR #266/#267/#268, redeploy `drmaicu-merge-gate` @ be6c60c): агент запрашивает гейт через `request_gate` → pending в state-репо `.merge-gate/pending/<action>.json`; владелец выдаёт OTP из поповера колокольчика или терминала; `merge_gate` сверяет sha256+action+PR+green CI и сжигает OTP после merge
- **OTP-BELL-POPOVER** (PR #273): hover-поповер на 🔔 вместо модалки (список pending, «Выдать OTP», копирование), общий 10с таймер Header, timeout fetch 15s, фильтр expired/merged (ручной merge скрывает карточку), diag пустого списка; OTP убран из шапки — `/api/otp/current` больше не отдаёт plaintext
- **UPDATES-UI-LAYOUT** (PR #272): модалки через createPortal (фикс «уехавшей за экран» модалки из-за backdrop-blur в header); versionError после 2 подряд неудач и вправо в строке диагностики; бейджи статуса вправо к заголовку; кнопка merge PR вправо в строке чипов; «Коммиты» только при >0; убрана строка автопроверки
- **CI-PATH-GATE** (PR #274): path-aware CI — UI-only PRы пропускают backend-suite (frontend mode)
- **PR-LIST-REFRESH** (PR #275): force-refresh списка open PR при смене remote head (кеш 120s был stale)
- **MIC-FASTER-MUTE** (PR #276): mute быстрее (300ms settle, cap 15s), client-side abort 20s, device_disabled в ответе
- **RELEASE**: version.py/package.json/package-lock.json (root + packages[""]) → 4.1.15; бейджи 5 доков → 4.1.15 (R-175); ROADMAP_CONSOLIDATED §13 RELEASE-4.1.15; CHANGELOG §v4.1.15 (CRLF)

## v4.1.14 — 02.12.2026 — микрофон: системный mute во всей системе (PR #263)

- **MIC-SYSTEM-WIDE-MUTE** (PR #263): клик по микрофону в панели drmAIcu выключает микрофон на уровне системы — PnP Disable-PnpDevice + ConsentStore\microphone=Deny в HKCU всегда и в HKLM при admin; unmute — restore (Remove-ItemProperty) HKCU/HKLM; аудит `_obs.emit('api.system.mic_mute', ...)`; MicBadge опрашивает GET /api/system/mic-power каждые 5 с и отражает внешнее состояние системы; тесты 40 passed
- **RELEASE**: version.py/package.json/package-lock.json (root + packages[""]) → 4.1.14; бейджи 5 доков → 4.1.14 (R-175); ROADMAP_CONSOLIDATED §13 RELEASE-4.1.14; CHANGELOG §v4.1.14 (CRLF)

## v4.1.13 — 01.12.2026 — микрофон: системный mute теперь работает (PR #255, #257)

- **STALE-ELEVATED-FLAG** (PR #255): takeover-инстанс, не дошедший до supervision, чистит `restart-elevated.flag` в finally — UAC-диалог больше не пропадает после takeover-таймаута; loser-exit флаг сохраняет
- **MIC-PNP-CMERRORCODE-HKCU** (PR #257): детект состояния PnP переведён с `Status` на `ConfigManagerErrorCode` (query/targets/post-check); mute — `HKCU ConsentStore\microphone=Deny` (работает без admin), unmute — restore HKCU + `HKLM=Allow` при admin; тесты 18 passed
- **RELEASE**: version.py/package.json/package-lock.json (root + packages[""]) → 4.1.13; бейджи 5 доков → 4.1.13 (R-175); ROADMAP §13 RELEASE-4.1.12/4.1.13

## v4.1.12 — 01.12.2026 — микрофон: robust system unmute + UI-версии/подвал (PR #248, #249, #243)

- **MIC-UNMUTE-ROBUST** (PR #248): системный unmute — шире PnP-фильтр (array/массив/\bmic\b), retry Enable-PnpDevice, post-check → `PARTIAL`/`reboot_required`, при unmute с admin — privacy-consent `ConsentStore\microphone=Allow`; UI-подсказка `shell.micReboot`; тесты +5
- **UI-VERSION-LABELS-FOOTER-FIXED** (PR #249): история обновлений всегда показывает `vX.Y.Z` (резолв версий для short-hash `[0-9a-f]{7,64}`), хеш — только фолбэк `#sha`; footer зафиксирован `fixed` (UI-gate: никогда не скрывается при скролле)
- **TAKEOVER-ORPHAN-REAP** (PR #243): launcher `--takeover` рипает собственных сирот на портах 8080/5173, таймаут с диагностикой портов/PID
- **RELEASE**: version.py/package.json/package-lock.json (root + packages[""]) → 4.1.12; бейджи 5 доков → 4.1.12 (R-175); ROADMAP §13 RELEASE-4.1.12


## v4.1.11 — 01.12.2026 — UAC-takeover hardening: без двойных окон и падений после рестарта с UAC (ветка vibe/takeover-hardening-c8d0a0)

- **UI-TAKEOVER-HARDENING**: launcher_supervisor takeover.lock (O_EXCL+stale-pid) — loser-окно выходит SystemExit(0) без bind-ошибки; stop() устойчив к ProcessLookupError; ELEVATED_FLAG проверяется до unlink; старт детей retry x3; win_elev UAC timeout 120s → uac_timeout без фолбэка ShellExecuteW; request_restart + /api/system/restart идемпотентны (флаг есть → без повторного relaunch); тесты +5, UI-gate +1
- **RELEASE**: version.py/package.json/package-lock.json (root + packages[""]) → 4.1.11; бейджи 5 доков → 4.1.11 (R-175); ROADMAP §13 RELEASE-4.1.11

## v4.1.10 — 01.12.2026 — перезапуск после автообновления с UAC (ветка vibe/updates-restart-elevated-c8d0a0)

- **UI-UPDATES-RESTART-ELEVATED**: POST /api/updates/restart → request_restart() на win32 без admin → core/win_elev.elevated_relaunch (Start-Process -Verb RunAs + ShellExecuteW runas, SE_ERR_CANCELLED=1223 → uac_cancelled): успех → restart-elevated.flag + takeover с admin, отмена → 409 без флагов; routes_system — обёртки _win_elev; тесты +4, UI-gate +1
- **RELEASE**: version.py/package.json/package-lock.json (root + packages[""]) → 4.1.10; бейджи 5 доков → 4.1.10 (R-175); ROADMAP §13 RELEASE-4.1.10

## v4.1.9 — 01.12.2026 — диагностика системного mute микрофона (admin/devices, подсказка UAC) + детали открытых PR (даты, области влияния) + фикс битой иконки — ветки vibe/mic-admin-hint-c8d0a0 + vibe/pr-areas-c8d0a0

- **SECURITY-CLEANUP (01.12.2026):** удалены публичные репо `slick`, `Xash3D-Emscripten`, `cheat-engine`, `Huawei-Unlock-Tool`, `AHK-Rare`, `CCTV`; `shakrdp`/`AkatsukiRDP` ToS-blocked — пропускаем; `MERGE_OTP` отвязан от деплоя `drmaicu-merge-gate` (остался только `MERGE_BOT_TOKEN`); org-hardening (invite-only/2FA) закрыт по решению owner; приватизация публичных репо отменена.
- **UI-MIC-ADMIN-HINT**: ответы /api/system/mic-power|mic-mute содержат admin и devices[]; PnP-фильтр шире (микрофон|microphone|гарнитура|headset); при ps_failed без admin — подсказка «нужен admin — Рестарт (UAC)» в ответе и в тултипе бейджа микрофона
- **UI-PR-AREAS**: в блоке «Открытые PR» у каждого PR даты created/updated (МСК) и чипы областей влияния по изменённым файлам (бэк/фронт/дизайн/обновления/доки/merge-gate); фикс иконки 🔀 (JSX-атрибут не разбирал \u-эскейп)
- **RELEASE**: version.py/package.json/package-lock.json (root + packages[""]) → 4.1.9; бейджи 5 доков → 4.1.9 (R-175); тесты +3, UI-gate +2

## v4.1.8 — 30.11.2026 — Рестарт с правами администратора через UAC (панель поднимается elevated, работает системный mute микрофона) — ветка vibe/restart-elevated-c8d0a0

- **SECURITY-MERGE-GATE v3 (PR #227, merge `84cd488` через gate+OTP):** `issue_otp` mint OTP → hash в приватный `drmaicu-gate-state`; `merge_gate` проверяет hash+pr+TTL и сжигает после merge. Без redeploy/secret-ручных правок.

- **SECURITY-MERGE-GATE live-test (01.12.2026):** PR #226 смержен через `merge_gate` + OTP (merge `d4c0b87`); негативные тесты пройдены (wrong OTP / bad token / closed PR → refuse).

- **UI-RESTART-ELEVATED**: win32 без admin → POST /api/system/restart (loopback origin-guard) поднимает launcher.bat --takeover через UAC (PowerShell Start-Process -Verb RunAs основной, ShellExecuteW фолбэк с SE_ERR_CANCELLED=1223); пишется restart-elevated.flag — старый супервизор гасит детей и выходит, elevated-экземпляр (--takeover) ждёт порты 8080/5173 и стартует детей с admin; отмена UAC → 409 uac_cancelled, панель не падает, UI показывает ошибку вместо зависшего спиннера; уже admin → обычный restart.flag; launcher.bat пробрасывает аргументы (%*)
- **UI-RESTART-ELEVATED-V2**: хард: честная отмена UAC, тултип микрофона показывает код ошибки PnP-mute ([ps_failed] и др.); GET /api/system/elevation → {supported, admin}; тултип кнопки Рестарт «с правами администратора (UAC)»
- **RELEASE**: version.py/package.json/package-lock.json (root + packages[""]) → 4.1.8; бейджи 5 доков → 4.1.8 (R-175); тесты +15, UI-gate +2

## v4.1.7 — 30.11.2026 — нет горизонтальной полосы таймера в мастере обновления; системный mute микрофона выключает ВСЕ устройства записи — ветка vibe/fix-timer-mic-c8d0a0

- **UI-NO-TIMER-BAR**: из «Мастер обновления drmAIcu» убран верхний горизонтальный бар обратного отсчёта автопроверки (2px progressbar); остался текст «следующая проверка через N с»; UI-гейты переведены на отсутствие полосы
- **UI-MIC-MUTE-ALL-DEVICES**: системный mute микрофона теперь выключает/включает ВСЕ PnP-устройства записи (все классы, имя микрофон/microphone), а не первое в AudioEndpoint; query отдаёт devices[]; фронт: start() не открывает микрофон при isMicMuted(), track.onended → stopAll/stopMic (выключение устройства в системе сразу глушит бейдж и Voice)
- **RELEASE**: version.py/package.json/package-lock.json (root + packages[""]) → 4.1.7; бейджи 5 доков → 4.1.7 (R-175)

## v4.1.6 — 30.11.2026 — микрофон: каскадный захват + полное системное отключение; PR-merge в автоапдейтере — ветки vibe/mic-fix-c8d0a0 + vibe/pr-merge-ui-c8d0a0 + vibe/mic-system-mute-c8d0a0

- **UI-MIC-FALLBACK**: MicBadge — каскадный getUserMedia (жёсткие constraints → plain `{ audio: true }` → перебор audioinput по `deviceId`); «микрофон не найден» — только если ни один захват не удался; NotAllowedError — сразу отказ
- **UI-PR-MERGE**: открытые PR + статусы CI в `versions().open_prs` (gh pr list/checks, фолбэк GitHub REST check-runs, кэш 120с); тост «PR с пройденными тестами» («Залить в main»/«Подробности»); в «Мастер обновления» — блок открытых PR со статус-чипами и для green кнопка «Залить в main и обновить» → POST `/api/updates/merge-pr` (только green, чистое дерево, ветка main, fetch pull/N/head + сверка sha, merge --no-ff + push origin main) → далее incoming-apply
- **UI-MIC-SYSTEM-MUTE**: полное отключение микрофона вместо per-tab — mute по всем вкладкам консоли (localStorage `drmMicMuted` + BroadcastChannel; MicBadge + VoiceTab стопорят потоки) + на Windows системное выключение устройства записи через PnP (`GET /api/system/mic-power`, `POST /api/system/mic-mute`, Disable/Enable-PnpDevice, loopback-guard, нужен admin); клик по бейджу глушит всё
- **RELEASE**: version.py/package.json/package-lock.json (root + packages[""]) → 4.1.6; бейджи 5 доков → 4.1.6 (R-175); тесты +18 backend, +3 UI-gate

## v4.1.5 — 30.11.2026 — тост о непушенных коммитах с «в main»/«Подробности» + push в мастере; Рестарт +2px; микрофон надёжнее

- **UI-UNPUSHED-PUSH**: при HEAD впереди origin/main — тост (sky) с кнопками «↑ в main» (POST /api/updates/push-main, origin-guard, push origin main:main) и «Подробности» (→ Updates); в мастере — список коммитов + «Пушить в main»; versions().unpushed (rev-list, без сети); Рестарт на 2px выше; MicBadge: guard mediaDevices + resume + ретрит + NotFound/NotAllowed; тесты +5 backend, +4 UI-gate

- **RELEASE**: version.py/package.json/package-lock.json (root + packages[""]) → 4.1.5; бейджи 5 доков → 4.1.5 (R-175)

## v4.1.4 — 30.11.2026 — UI-WIZARD-FIXES: нет «—» при npm ci, убран горизонтальный ProgressBar, чип Дизайн зелёный

- **UI-WIZARD-FIXES**: useUpdateWizard при ошибке полла не сбрасывает versions (carry-forward); из «Мастер обновления» удалена горизонтальная полоса прогресса шага (ProgressBar), текстовый статус остался, верхняя 2px полоска отсчёта на месте; чип «Дизайн · UI shell» зелёный; UI-gate +3 (8/8)

- **RELEASE**: version.py/package.json/package-lock.json (root + packages[""]) → 4.1.4; бейджи 5 доков → 4.1.4 (R-175)

## v4.1.3 — 30.11.2026 — утверждённый UI shell: микроблок V1, дуга по рамке кнопки B1, динамический подвал

- **UI-SHELL-APPROVED**: подвал — динамическая высота по блокам footerMetrics/footerStatus (`footerHeightPx`, 36px/ряд; TabLayout/тосты от той же высоты), сегменты метрик с подложкой без рамки; шапка — MicBadge перед PRIVACY OFF (широкий блок 120px, чёрный фон, белая/красная иконка, зелёный уровень с точкой; клик = полное выключение микрофона, stop() треков); зелёная sync-кнопка с прогресс-дугой по собственной рамке (emerald #34d399, 10с по часовой) при отсутствии обновлений; amber-пилюля с пилюльным контуром при наличии; полоска автопроверки Updates 3px→2px; UI-gate тесты +5
- **RELEASE**: version.py/package.json/package-lock.json (root + packages[""]) → 4.1.3 — автоапдейтер увидит 4.1.3 > 4.1.2; бейджи 5 доков → 4.1.3 (R-175); full pytest 1699 passed/1 skipped; tsc/build/test:frontend green
- **SECURITY-LAYER1 (30.11.2026):** GitHub-hardening — `.github/CODEOWNERS` (`57ca780`), ruleset на `main` drmAIcu (PR+1 approve+code-owner+8 CI checks, no force-push/delete, bypass=dreamkinRU), ruleset `default-owner-approval` на дефолтных ветках публичных репо, app `mistralai` сужен до 3 selected repos.
- **SECURITY-MERGE-GATE (PR #223, merge `66795e0`, CI green 8/8):** `studio/merge_gate/` — workflow `merge_gate`: merge только после owner-approve + green checks + OTP (`merge_otp`); деплой `drmaicu-merge-gate` (hardened), PAT `merge_bot_token` (only drmAIcu, PR RW + Checks R).

## v4.1.2 — 30.11.2026 — автопроверка версий реально опрашивает GitHub (ls-remote + fetch при сдвиге origin/main)

- **UI-AUTOCHECK-REFRESH**: GET /api/updates/versions → `versions(refresh_remote=True)`; `UpdateManager.refresh_remote()` — throttled (min 8s) + busy-guard `git ls-remote` (timeout 8s), `fetch --no-tags` (timeout 30s) только при сдвиге remote-head; `_validate_official_remote`; never raises (офлайн → кэш); toast о новой версии + проверка при перезагрузке снова работают; тесты +4 (7/7 green)
- **RELEASE**: version.py/package.json/package-lock.json (root + packages[""]) → 4.1.2 — автоапдейтер увидит 4.1.2 > 4.1.1; бейджи 5 доков → 4.1.2 (R-175); full pytest 1694 passed/1 skipped; pyflakes clean

## v4.1.1 — 30.11.2026 — footer-фиксы (CPU/Сеть в подвале) + dekod win32-консолей + flaky-тест

- **UI-FOOTER-METRICS-FIX**: счетчики CPU/Сеть в подвале — win32 CPU: `wmic cpu get loadpercentage` первым, затем CIM (timeout 6s); `netstat -e`: колонки по 2+ пробелам (Bytes-группы вида "1 234 567" склеиваются) + fallback-строка Байты; фронт: carry-forward последних ненулевых cpu/netMbps; диск убран из подвала (кластер дисков остается в шапке)
- **UI-NET-ENCODING-FIX**: счетчик Сеть на RU Windows — win32-subprocess без `text=True`, новый `_decode_console_bytes` (UTF-16 для wmic, cp866/cp1251 для netstat/powershell); тесты +3 с реальными байтами (cp866/UTF-16)
- **CI-FLAKY-FIX**: починен flaky `test_unknown_schema_fail_closed_no_overwrite` (гонка `_save` в download-потоке vs перезапись state-файла в тесте)
- **RELEASE**: version.py/package.json/package-lock.json (root + packages[""]) → 4.1.1 — для доступа фиксов в автоапдейтеру консоли; бейджи 5 доков → 4.1.1 (R-175); full pytest 1690 passed/1 skipped; tsc/build/test:frontend green

## v4.1.0 — 30.11.2026 — волна 9 (v4.1+, §9.4) + UI shell «Бар B» (PR #214)

- **UI-SHELL (PR #214, merge `c958108` + fix `047ecf5`)**: рельс «Бар B» 56↔240px (emerald/sky/fuchsia, RU Консоль/Агенты/Голос/Экран/Настройки, tooltip, бейджи, шестерёнка), шапка 32px (лого, таб, кластер дисков + sync-кнопка, колокольчик, чип версии, кнопка обновления), подвал 72px (метрики со спарклайнами, ряд статуса), i18n RU/EN + темы dark/light + редактор блоков (appearance-only); Updates variant 3 (KPI с датами МСК, шаги elapsed/ETA, единый журнал), фоновая проверка версий каждые 10 с + одноразовый toast, без автоприменения

- **R-175 DOC-DRIFT-GATE DONE — PR #208 (lane50, issue #199, merge `8374f3c`, CI green 7/7):** `tests/test_docs_version_sync.py` — CI-gate дрейфа версий шапок 5 доков (README/ARCHITECTURE/USER_GUIDE/NEW_FEATURES/HANDOFF) vs `version.py` (fail-closed, 10 тестов incl. negative).
- **R-172 ROUTER-PROFILES DONE — PR #210 (lane49, issue #198, merge `3fe03c2`, CI green 7/7):** `core/router/profiles.py` — пресеты private/balanced/vibe_coding; `GET /api/router/profiles`; `POST /api/router/profile/select` (origin-guard + confirmation token, atomic `data/router/policy.json`, hot-reload по mtime); matrix soft-preference `local.coder`; UI-select в RouterTab; `tests/test_lane49_router_profiles.py` (10).
- **R-171 QUOTA-LEDGER DONE — PR #218 (lane48, issue #197, merge `2763ca9`, CI green 7/7):** `core/quota/ledger.py` — SQLite ledger `data/quota/ledger.db` (usage по окнам minute/day/week, cooldown после 429, hard-stop по бюджету из settings, fail-closed corrupt БД); `GET /api/quota/summary|ledger` read-only, `POST /api/quota/reset` (origin-guard + single-use token); запись usage из router failover и `/api/task`(+stream meta); matrix skip `why=ledger:*`; CLI `drmaicu usage --csv`; панель в ProvidersTab; `tests/test_lane48_quota_ledger.py` (23).
- **R-179 OBS-DASHBOARD DONE — PR #213 (lane51, issue #200, merge `8a0d83b`, CI green 7/7):** `core/obs_summary.py` + `GET /api/obs/summary` (read-only, redaction SEC-02, fail-closed UNAVAILABLE) + ObsSummaryPanel (poll 15s); `tests/test_lane51_obs_summary.py` (9).
- **R-173 TASK-BENCH DONE — PR #216 (lane53, issue #202, merge `93e6bfa`, CI green 7/7):** `data/bench/tasks.json` (20 file-based задач, threshold 0.9) + `core/vibe/bench.py` (worktree-изоляция, local-only, self-check, fail-closed, метрики bench.*) + `tests/test_lane53_task_bench.py` (17).
- **R-177 VOICE-QUALITY DONE — PR #211 (lane56, issue #205, merge `45536c3`, CI green 7/7):** RU-bench локального голоса — `data/voice/bench/ru_phrases.json` + `core/voice/bench.py` (WER ≤ 6% ASR, TTS p95 ≤ 800 ms; история + метрики voice.bench.* + алерты); `GET /api/voice/bench` read-only, `POST /api/voice/bench/run` (origin-guard, fail-closed 503); `tests/test_lane56_voice_bench.py` (9).
- **R-178 MEMORY-PERSONA DONE — PR #215 (lane57, issue #206, merge `021c314`, CI green 7/7):** `core/memory/profiles.py` (профили persona, export/import с redaction, envelope fail-closed) + per-fact TTL + `GET /api/memory/profiles|export` read-only + `POST /api/memory/profile|import|forget` (origin-guard + WRITE token) + UI в SkillsTab; `tests/test_lane57_memory_persona.py` (15). **Волна 9 (R-171..R-180) закрыта полностью.**
- **MONITOR (PR #209, merge `7b3f966`, CI green 7/7):** `studio/monitor/` — workflow `repo_monitor` + деплой `drmaicu-monitor` + schedule PT2M (дайджест по всем репо owner, read-only; `GITHUB_TOKEN` из workspace secret `github_token` для authenticated-режима).
- **R-176 SCREEN-STAB DONE — PR #217 (lane55, issue #204, merge `aeff29a`, CI green 7/7):** `core/screen/` — UIA-first (+select/expand/scroll, gateway WRITE+token), bbox-refined resolve (`uia_audit.py`), VLM-tier local-first (cloud opt-in), bench 8 сценариев + метрики `screen.computer_use.*` + `screen.uia_first_share`, domain targets ≥0.80/≥0.50; guardrails fail-closed; `tests/test_lane55_screen_stab.py` (58).
- **R-174 E2E-REGRESSION DONE — PR #212 (lane54, issue #203, merge `53979ac`, CI green 8/8 incl. новый job):** `tests/test_e2e_regression.py` — единый fail-closed regression-pack (10 сценариев: router/quota/memory/skills/voice/screen/mcp/vibe/providers/obs) + job `e2e-regression` в CI (slim-deps, skip на docs-only).
- **R-180 REAUDIT-GATE DONE — PR #207 (lane52, issue #201, merge `a875f2e`, CI green 7/7):** `tests/test_dod_audit.py` append — CI-gate свежести §13/DOD_AUDIT (RELEASE-<VERSION> vs `version.py`, валидные даты/ссылки LANE-строк, покрытие DOD_AUDIT, fail-closed); 6 новых тестов.
- **MONITOR-2 (PR #221, merge `f11d348`, CI green 8/8):** `studio/monitor/` — focus-only скан (`dreamkinRU/drmAIcu` по умолчанию, опц. `repos`); без листинга всех репо owner; workspace secret `github_token` → `GITHUB_TOKEN` привязан к деплою `drmaicu-monitor` (authenticated=true).

## v4.0.1 — 30.11.2026 — owner decisions + lint-gate + актуализация документации (PR #186 merge; docs-only follow-up; HEAD `5c9bf2f`)

- **Owner decisions (§12.3/§12.5, решено владельцем 30.11.2026):**
  - п.1 — доступность облачных провайдеров/ключей: read-only `GET /api/providers/availability` (cloud ключи — только bool + квоты, секреты не отдаются; `local_engines`; llamacpp modes) — `api/routes_providers.py`;
  - п.2 — голосовой интерфейс ТОЛЬКО русский: `language=ru` clamp в `core/voice/store.py` + `/api/voice/transcribe|turn` (`api/routes_voice.py`);
  - §12.5 R-073 — встроенный llama.cpp: `engine_modes()` (`external_server`/`embedded`) в `core/providers/llamacpp.py`, видимость в `/api/providers/availability`.
  - Тесты: `tests/test_owner_decisions.py` (4).
- **PR #186 (lane39 AUDIT-HARDENING, CI green 7/7):** LINT-01 pyflakes-gate (`tests/test_lint_gate.py`; pyflakes добавлен в `requirements-dev.txt` + CI engine/integration), dead-code cleanup (неиспользуемые импорты/локалы в 24 файлах), docs-дрейф версий README/ARCHITECTURE/USER_GUIDE по `version.py`.
- **Release v4.0.1:** bump `version.py` + `package.json` + `package-lock.json` (root + `packages[""]` → 4.0.1); `docs/DOD_AUDIT.md` regenerated; ROADMAP_CONSOLIDATED §12 notes + §13 OWNER-DECISIONS.
- **Актуализация документации (docs-only, 30.11.2026):** README/ARCHITECTURE/USER_GUIDE/NEW_FEATURES/HANDOFF → v4.0.1 Vision (PR #10–#195, патчи 144–176, 1537 тестов (1534 passed, 3 skipped)); `docs/ROADMAP_CONSOLIDATED.md` ред. 1.1 — Vision 4.x закрыт на v4.0.0, добавлен §9.4 «Дальнейший план v4.1+» (R-171..R-182, по важности и скорости внедрения) + §13 RELEASE-4.0.1/DOC-ACTUAL-401; `docs/ROADMAP_ARCHIVE.md` §9.3 → PRIORITIZED; `docs/ROADMAP.md` — deprecation-notice (R-168); эта секция (CRLF).
- **Проверки:** `tests/test_docs_hygiene.py`, `tests/test_dod_audit.py`, `tests/test_docs_list.py`, `tests/test_docs_api.py` — green; полный suite: 1537 collected, 1534 passed, 3 skipped.

## v4.0.0 Vision — 29.11.2026 — Vision 4.x complete (фазы B–E + домены §9.2, волна 8: lane43..lane47, issue #190..#194 → PR #195, CI green 7/7, merge в main)

- **Major bump 3.19.30 → 4.0.0**: ROADMAP маппит umbrella Vision 4.x (фазы B–E, §4–§7) на v4.x; все фазы закрыты, волна 8 закрыла домены §9.2 (R-121..R-147). `version.py` + `package.json` + `package-lock.json`.
- lane43 R-121 MCP: `core/mcp/domain.py` + read-only `GET /api/mcp/domain/status` (servers без секретов, tools→capabilities mapping, метрики mcp.*, targets §10.1; без side-effects) + панель домена в McpTab; `tests/test_lane43_mcp_domain.py` (3).
- lane44 R-124+R-134 VOICE: `core/voice/domain.py` + `GET /api/voice/domain/status` (backends/tiers, loop e2e p50/p95, канал push-to-talk, consent redacted, voice.* метрики) + панель VoiceTab; `tests/test_lane44_voice_domain.py` (3).
- lane45 R-125+R-135 DESK: `core/screen/domain.py` + `GET /api/screen/domain/status` (backends, активный VLM-tier, метаданные shot без пикселей, gate-счётчики, computer_use_success_rate) + панель ScreenTab; `tests/test_lane45_screen_domain.py` (3).
- lane46 R-126+R-136+R-147 AUTONOMY-SEC: `core/vibe/autonomy.py` + `GET /api/vibe/autonomy/status` (runs/лимиты/kill-switch, сценарии по mode, pending confirmations redacted); R-147 deny-by-default — append `classify_permission`/`is_known_permission` (unknown → CRITICAL) в `core/plugins/permissions.py`, `unknown_permission_guard` в `guards.py`, `permission_policy_report` в `core/audit`, read-only `GET /api/security/permissions`; панель AutoTab; `tests/test_lane46_autonomy_sec.py` (4).
- lane47 R-137..R-146 DOD-AUDIT: `docs/DOD_AUDIT.md` + `tests/test_dod_audit.py` (матрица 57 lane × 10 полей DoD §10.2).
- UI: общий `DomainStatusPanel` (poll 15s) в McpTab/VoiceTab/ScreenTab/AutoTab; `DomainStatusResponse` в types; `POLL_INTERVALS.DOMAIN_STATUS`.
- ROADMAP_CONSOLIDATED §9.2: R-121/R-124/R-125/R-126/R-134/R-135/R-136/R-147/R-137..R-146 → DONE (волна 8) + строки §13 LANE43..LANE47 (append-only, ADR-15).

## v3.19.30 Model — 29.11.2026 — волна 7 (lane34/lane36/lane37/lane38; issue #176/#178/#179/#180 → PR #182–#185, CI green, смержены в main)

- **§9.1 R-096 DONE (lane34, PR #182)**: единый Inference Router — `route()` + envelope sse-v1, kinds judge/fast, глобальный no-cloud toggle из settings.json, REST `/api/router/route/default`, `/api/router/envelope`, чип в RouterTab.
- **§9.1 R-111 DONE (lane36, PR #183)**: vibe pipeline — N вариантов от разных моделей → self-check каждого (R-092 песочница) → judge → winner; REST `POST /api/vibe/pipeline/run` (patch без автоприменения), режим pipeline в VibeTab.
- **§9.2 R-117/R-118/R-120 DONE (lane37, PR #184)**: единый health локальных движков (`/api/local/health` + чип), политика роутинга `data/router/policy.json` (`/api/router/policy`, хук в matrix), skill-раннер `POST /api/skills/run` (redaction, WRITE — с confirmation token) + кнопка Run в SkillsTab.
- **§9.2 R-119/R-122/R-123 DONE (lane38, PR #185)**: долговременная память агента (jsonl, REST `/api/memory/*`); пресеты vibe-цикла (`/api/vibe/presets`, select в VibeTab); алерты по метрикам obs (`/api/obs/alerts`).
- pytest (ключевые) green, typecheck/build/test:frontend чисто; релиз v3.19.30

## v3.19.29 Model — 29.11.2026 — хвост волн 5+6 (lane26 + lane32; issue #156/#162 → PR #173/#172, CI green, смержены в main)

- **Волна 5 хвост: R-092 vibe-loop self-check (lane26, PR #173)** — патч → git worktree-песочница → apply → целевые pytest + typecheck → verdict pass/fail, fail-closed; REST `/api/vibe/selfcheck/{status,run}`; VibeTab.
- **Волна 6 хвост: R-073 llama.cpp провайдер (lane32, PR #172)** — `core/providers/llamacpp.py`, порт 8090, hot-swap, VRAM-claims, SSRF local-only; регистрация в profiles/matrix/agent_engine/audit/catalog.
- **Фикс flaky-теста: FakeEmbedder в test_rag_docs переведён на sha256 (был hash() → PYTHONHASHSEED).**
- pytest (ключевые) green, typecheck/build чисто; релиз v3.19.29

## v3.19.29 (draft, lane26 VIBE-SELFCHECK) — волна 5 — issue #156, ветка `vibe/lane26-vibe-selfcheck-r092-df2011` — §8.6 R-092 DONE

- **Lane26 VIBE-SELFCHECK (issue #156): R-092 DONE** — self-check vibe-цикла в изолированной песочнице: `core/vibe/selfcheck.py` (worktree → apply → pytest/typecheck, verdict pass/fail, fail-closed), хук `get_vibe_loop`, REST `/api/vibe/selfcheck/{status,run}`, VibeTab, `tests/test_vibe_selfcheck.py` (10).

## v3.19.29 (draft, lane32 LLAMACPP) — волна 6 — issue #162, ветка `vibe/lane32-llamacpp-r073-df2011` — §8.2 R-073 DONE

- **Lane32 LLAMACPP (issue #162): R-073 DONE** — llama.cpp-провайдер отдельно от Ollama: `core/providers/llamacpp.py` (start/stop/hot-swap llama-server на порту 8090, health `/v1/models`, chat `/v1/chat/completions`, VRAM-claims ResourceGovernor + n_gpu_layers auto, SSRF local-only), регистрация в `providers_profile`/`matrix`/`agent_engine`, `tests/test_llamacpp_provider.py` (15), `docs/LLAMACPP.md`.

## v3.19.28 Model — 29.11.2026 — волны 5+6 (lane24–lane31, lane33; issue #154–#163 → PR #164–#171, все CI зелёные, смержены в main)

- **Волна 5: R-082 intent-слой (lane24, PR #165), R-084 диалог/barge-in/wake word (lane25, PR #168), R-107/R-108 офлайн ASR/TTS (lane27, PR #167), R-095 + R-097/R-098 Local Model Manager (lane28, PR #171) — DONE.**
- **Волна 6: R-099 privacy-стирание (lane29, PR #170), R-113 context-browsing (lane30, PR #164), R-115 RAG по docs/ (lane31, PR #166), R-127 doctor + R-131 e2e-набор (lane33, PR #169) — DONE.**
- **Фиксы CI по ходу: posix-se separators в path local_models (windows), ASCII-safe JSON в doctor CLI (windows).**
- **Ещё в работе: lane26 (R-092 vibe self-check), lane32 (R-073 llama.cpp).**
- pytest 1057 passed (локально, игнор-лист nicegui/ollama), typecheck/build/test:frontend чисто; релиз v3.19.28


## v3.19.28 (draft, без релиза) — lane27 OFFLINE-VOICE (issue #157, ветка `vibe/lane27-offline-voice-r107-r108-df2011`) — волна 5: §9.1 R-107/R-108 DONE

- **Lane27 OFFLINE-VOICE (issue #157): R-107/R-108 DONE** — локальный ASR (faster-whisper) + локальный TTS (Piper) из `data/voice/models/` (gitignored): новые `core/voice/local_models.py` (каталог/кэш моделей, `download()` через huggingface_hub / HTTPS по URL каталога с SSRF-gate, прогресс), `core/voice/asr_local.py` (R-107: провайдер `local:<tier>`, VRAM-aware выбор tier + LRU-eviction загрузки/выгрузки, `local_model_missing` → fallback на текущий STT-провайдер), `core/voice/tts_local.py` (R-108: `local:piper`, выбор голоса, clamp скорости, VRAM/CPU-режим, cloud TTS — только opt-in ADR-09); провайдеры `local:` встроены в канал `core/voice/asr.py`/`tts.py` (`provider=` + `provider_fallback`, реестр провайдеров не тронут); REST `api/routes_voice_local.py` (+1 строка в `ALL_ROUTERS`: read-only `GET /api/voice/local/status|models`, mutating origin-guard `POST /api/voice/local/download`); `tests/test_voice_local.py` (31, моки без скачивания моделей); `docs/VOICE_LOCAL.md`; `src/types/index.ts` (append); ROADMAP §9.1 R-107/R-108 → DONE + §13 LANE27; версия НЕ повышена (владелец релиза); CI green (pytest локально; faster-whisper/piper/huggingface_hub — опциональны, lazy import).
## v3.19.27 (draft, lane28 MODEL-MGMT) — issue #158, ветка `vibe/lane28-model-mgmt-r095-r097-r098-df2011` — §9.1 R-095/R-097/R-098 DONE
- **Lane28 MODEL-MGMT (issue #158, §9.1): R-095 DONE** — Local Model Manager: новый пакет `core/models/` (`manager.py`: скачивание GGUF через huggingface_hub (lazy-import) с прогрессом и отменой, кэш `data/models/cache/`, удаление, импорт в Ollama `POST /api/create`; state `data/models/manager.json` — envelope STORAGE_CONTRACT §8.1 owner `core/models/manager`, fail-closed на unknown schema); новые модели регистрируются в `core/model_registry.py` (provider `llamacpp`, kind `local`, source `manager`, поле `file` = {path, sha256, repo_id, revision, backend}); REST `api/routes_providers.py` append: `GET /api/models/manager[/jobs]` + mutating `POST /api/models/manager/{download,import-ollama,cancel,delete}` (origin-guard SEC-01; HF-токен — только в Authorization-заголовке запроса, НЕ в state/логах SEC-02); UI ModelsTab `ManagerPanel` (download/cancel/delete/import, прогресс jobs); `.gitignore` + `data/models/README.md`.
- **R-097 DONE** — бенчмарки локальных моделей: `core/models/bench.py` (tok/s + TTFT на детерминированных fixtures `data/models/bench/fixtures.json`, в git; ollama NDJSON + openai SSE stream; история `data/models/bench/history.json` envelope cap 200; метрики OBS-01 `models.bench.run/runs/ttft_sec.last/tps.last/tokens.last`); REST `GET /api/models/bench` + mutating `POST /api/models/bench/run` (origin-guard); UI `BenchPanel`.
- **R-098 DONE** — VRAM offload-advisor: `core/models/vram_advisor.py` (автоподбор `n_gpu_layers` под free VRAM − reserve − claims R-071 и размер модели/контекст: эвристика веса (params_b×bpp) + KV-cache + замер через `core.obs.sample_resources`; «unsupported ≠ 0» OBS-01 → fail-open `n_gpu_layers=-1`, не 0); REST `GET /api/models/advisor` + mutating `POST /api/models/advisor/recommend`; UI `AdvisorPanel`; метрики `models.advisor.*`.
- **Тесты**: `tests/test_model_manager.py` + `tests/test_model_bench.py` + `tests/test_vram_advisor.py` (23: валидация путей, envelope fail-closed, download/progress/cancel/delete + token не в state/obs, bench NDJSON+SSE+история, advisor full/partial/cpu/unknown, e2e origin-guard 403/200). ROADMAP §9.1 R-095/097/098 → DONE + §13 LANE28-MODEL-MGMT; docs/ROUTER.md §12 + OBSERVABILITY.md; версия НЕ повышена (релиз после merge — владелец релиза).
## v3.19.27 (draft, не релизнуто) — lane29 PRIVACY (issue #159, ветка `vibe/lane29-privacy-r099-df2011`) — §9.1 R-099 DONE
- **R-099 (LOCAL-05) DONE** — приватный режим: глобальный toggle `privacy_mode` (envelope STORAGE_CONTRACT `data/privacy/state.json`, owner `privacy`, atomic write, fail-closed на unknown schema — no downgrade; CORRUPT/UNKNOWN читаются как ON); при ON любой внешний (non-loopback) вызов запрещён fail-closed ДО сети — failover cloud-hops вне цепочки и блокируются в run() (`skipped: privacy_blocked`, journal + OBS), MCP external отклоняется в `validate_mcp_url`, исходящие URL провайдеров — только loopback (`guarded_base_url`).
- **Redaction (SEC-02) — всегда**, даже при OFF: `core/privacy.py` `redact()/redact_obj()` через `api/shared.redact_text` в точке исходящего запроса; журнал `data/privacy/journal.jsonl` уже redacted; секреты — только env/OS credential store.
- **Файлы:** новые `core/privacy.py`, `api/routes_privacy.py` (`GET /api/privacy/status|journal` read-only + `POST /api/privacy/mode` mutating, origin-guard SEC-01, 400/409; регистрация в `api/__init__.py`), `src/components/layout/PrivacyBadge.tsx` + 1 строка в `Header.tsx` + `PrivacyStatus` в `src/types/index.ts`, `tests/test_privacy_mode.py` (18), `docs/PRIVACY.md`, `data/privacy/README.md`; append: `core/router/failover.py` (хуки), `core/mcp/transports.py` (хук), `.gitignore`, ROADMAP §9.1 R-099 → DONE + §13 LANE29-PRIVACY.
- **Проверки:** pytest (test_privacy_mode + test_security_guard + failover/mcp/docs — зелёные локально), typecheck/build/test:frontend — зелёные. Версия НЕ повышена (релиз v3.19.27 — владелец волны).
## v3.19.27 (lane31 RAG-DOCS) — 29.11.2026 — волна 6: §9.1 R-115 DONE — версия НЕ повышена (владелец мерджит)
- **Lane31 RAG-DOCS (issue #161): R-115 DONE** — локальный RAG по документации проекта (embeddings-индекс): `core/rag/` (`embed.py` — локальная embed-модель из model registry по purpose/имени + Ollama `/api/embed`, ленивая загрузка, без внешних вызовов ADR-09; `index.py` — индексация `*.md` корня + `docs/` как в `/api/docs/list`, чанкинг, индекс `data/rag/index.json` — STORAGE_CONTRACT envelope, gitignored, reindex идемпотентен по sha256; `search.py` — top-k cosine), REST `api/routes_rag.py` (`GET /api/rag/status`, read-only `POST /api/rag/search`, mutating `POST /api/rag/reindex` + origin-guard SEC-01) + append в `api/__init__.py`, `tests/test_rag_docs.py` (mock-embeddings, временная docs-папка), `docs/RAG.md`, `.gitignore` (`data/rag/`), `src/types/index.ts` (RAG-типы); ROADMAP §9.1 R-115 → DONE + §13 LANE31-RAG-DOCS.

## v3.19.27 Model (Текущая) — 29.11.2026 — roadmap triage: что делаем дальше (решения владельца)

- **Волна 5 (решение «точно делаем»): R-082 intent-слой, R-084 диалог/barge-in/wake word, R-092 vibe-loop self-check.**
- **Волна 6: R-073 llama.cpp, R-095 Local Model Manager, R-107/108/109 офлайн-голос (ASR/TTS/PTT), R-097/098 бенчмарки+VRAM-advisor, R-099/113/115 приватность+context+RAG, R-134/135/136 UX** (R-099 и R-136 — первыми).
- **Позже/бэклог**: R-065 AUTO-02 (остаётся DEFERRED по ADR-08), R-111/122/123, R-117..R-147, R-127..R-133.
- **§9**: уже покрытые пункты (R-100/101/102/103/104/105/106/110/112/114/116) закрыты как COVERED by R-xxx; §9.3 (календарь R-148..R-161) вынесена в `docs/ROADMAP_ARCHIVE.md`. Протокол — §3.17 в ROADMAP_CONSOLIDATED.

**Lane25 VOICE-DIALOG (issue #155, ветка `vibe/lane25-voice-dialog-r084-df2011`, draft PR): R-084 (VOICE-05, P3→P2) → DONE** — `core/voice/wakeword.py` (новый: wake word, openWakeWord lazy, строго opt-in ВЫКЛ по умолчанию, available=false с причиной, threshold+refractory), `core/voice/channel.py` (barge-in в MicChannel + `DialogSession`: непрерывный диалог поверх R-081..R-083, multi-reply без PTT с таймаутом, VRAM-claims consumer voice через ResourceGovernor R-071, idle_unload), `api/routes_voice_session.py` (новый, ALL_ROUTERS: GET session/state|wakeword, POST start/stop/push/interrupt/playback/config под origin-guard), UI VoiceTab (wake word toggle, barge-in индикатор, сессия) + `src/types/index.ts` + `src/services/voice.ts` (append); `tests/test_voice_dialog.py` (16, фейки без моделей); `docs/VOICE.md` секция lane25, ROADMAP §8.4 R-084 → DONE + §13 LANE25-VOICE-DIALOG; версия НЕ повышена (запрещено issue); CHANGELOG append (CRLF).
## v3.19.26 Model — 29.11.2026 — волна 4 (lane19–lane23): §8.6 router hardening + §8.5 screen actions DONE

- **Lane21 ROUTER-TASK (PR #151, issue #146): R-093/R-094 DONE** — роутинг по типу задачи (`core/router/matrix.py`: TASK_KINDS += stt/tts/screen, simulate + reason trace, VRAM-лимиты из model_registry), REST `/api/router/tasks|simulate`, UI RouterTab; метрики vibe-циклов в OBS-01 (`core/obs.py` `vibe_metrics()`, `/api/obs/metrics`, панель в VibeTab).
- **Lane19 QUOTA-AUDIT (PR #150, issue #144): R-090 DONE** — единый разбор 429/401/quota/rate-limit из HTTP-ответов (`core/router/quota.py` `classify_response`, fail-closed), daily/weekly счётчики в `data/router/quota.json`, REST `/api/providers/quota-audit*`, badges в ProvidersTab.
- **Lane20 FALLBACK-CHAIN (PR #149, issue #145): R-091 DONE** — авто-цепочка local → cloud-A → cloud-B (`core/router/{failover,triggers}.py`): триггер quota 429 (ADR-12) + local_unavailable/timeout (opt-in), `allow_cloud` opt-in (ADR-09), health pre-check, политика chain_order/max_hops/cooldown, каждый hop в OBS-01 + journal.
- **Lane23 SCREEN-GUARD (PR #152, issue #148): R-088/R-089 DONE** — guardrails (`core/screen/guardrails.py`, политика `data/screen/guardrails.json`, fail-closed; whitelist/blacklist приложений, запрет injection в UAC/Credential/парольные поля; нарушения → OBS-01); наблюдаемый READ-режим `GET /api/screen/context` (redaction) + секции в ScreenTab.
- **Lane22 SCREEN-UIA2 (PR #153, issue #147): R-087 DONE** — UIA-first действия (`core/screen/uia_actions.py`: resolve vision-index→UIA→Invoke/Value→vision-fallback, execute click/type/hotkeys, dry-run, rate-limit, abort; WRITE через Gateway с подтверждением), REST `/api/screen-auto/uia/*`, UI `ScreenUiaActionsPanel` в ScreenTab.
- **Merge**: все 5 PR зелёные в CI (ubuntu+windows), смержены локально в main (union-resolve конфликтов CHANGELOG/ROADMAP/ROUTER/SCREEN_AUTOMATION; ScreenTab.tsx и types/index.ts сведены вручную — обе панели на месте); pytest 902 passed (локально, без ollama/nicegui-модулей + новые lane-тесты); typecheck/build/test:frontend чисто; bump версий; §13 RELEASE-3.19.26.

## v3.19.25 (draft, не релизнуто) — lane21 ROUTER-TASK (issue #146, ветка `vibe/lane21-router-task-df2011`) — §8.6 R-093/R-094 DONE

- **R-093 (ROUTE-02) DONE** — роутинг по типу задачи: `core/router/matrix.py` (TASK_KINDS += stt/tts/screen, screen→vision R-086; merge purposes/size_gb из `core/model_registry` — VRAM-лимит, lazy read-only; `simulate(task)` read-only + reason trace; `task_kinds()`; дефолтные локальные stt/tts-модели), REST `api/routes_router.py` (read-only `GET /api/router/tasks` + `POST /api/router/simulate`), UI RouterTab (overview task→model, «почему выбрана эта модель» — trace, колонка purposes), `core/router/__init__.py` экспорты.
- **R-094 (VIBE-METRICS) DONE** — метрики vibe-циклов поверх OBS-01: `core/obs.py` (аддитивно, без ломки существующих): `vibe_metrics()` read-only из `core.vibe` state (1st-iteration success, success rate, задержки run'ов avg/last, tokens/cost, counters), `snapshot_metrics()['vibe']` + gauges/counters `vibe.*`; REST `GET /api/obs/metrics` отдаёт `metrics.vibe` (correlation ID из X-Correlation-ID); UI VibeTab — панель счётчиков.
- **Файлы:** `src/types/index.ts` (RouterTaskKind += stt/tts/screen, RouterSimulate/Tasks/Trace, ObsVibeMetrics/ObsMetricsResponse), `src/components/tabs/RouterTab.tsx`, `src/components/tabs/VibeTab.tsx`, `tests/test_router_matrix_task.py` + `tests/test_obs_vibe_metrics.py` (16), `docs/ROUTER.md` §11, `docs/OBSERVABILITY.md` (R-094), ROADMAP §8.6 → DONE + §13 LANE21-ROUTER-TASK.
- **Проверки:** pytest (test_router_*, test_obs*), `npm run typecheck`, `npm run build`, `npm run test:frontend` — зелёные. Версия НЕ повышена (v3.19.25).

## v3.19.25 Model (Текущая) — 29.11.2026 — локальный патч: фикс мастера обновлений (R-170 / UPD-08)

- **R-170 (UPD-08) DONE** — баг: при нажатии «Входящая синхронизация» без входящих обновлений (state=CHECKED, behind=0) шаг 2 мастера навсегда показывал «Выполняется…». Теперь `updateSteps(state, nothingToApply)` — шаги 2/3 в состоянии pending (`src/components/tabs/updatePresentation.ts`, `src/components/updates/useUpdateWizard.ts`); ассерты в `tests/update_presentation.test.mjs` (`npm run test:frontend` green).
- **Далее**: волна 4 — lane19–lane23 (§8.6: R-090 аудит лимитов, R-091 авто-цепочка fallback, R-093 роутинг по типу задачи + R-094 метрики vibe-циклов; §8.5: R-087 UIA-first, R-088 guardrails + R-089 READ-режим).
- **Проверка**: pytest (локально, без ollama/nicegui-модулей), `npm run test:frontend`, `npm run typecheck`, `npm run build` — чисто.

**Lane23 SCREEN-GUARD (issue #148, ветка `vibe/lane23-screen-guardrails-df2011`, draft PR): R-088/R-089 → DONE** — `core/screen/guardrails.py` (whitelist/blacklist приложений/оков, запрет injection в UAC/Credential UI/пароли, fail-closed unknown→block, политика `data/screen/guardrails.json` envelope+fail-closed, violations → OBS-01/journal; REST `/api/screen-auto/guardrails*` в `api/routes_screen_auto.py`), R-089 READ-режим: `uia_audit.read_context()` + `GET /api/screen/context` (read-only, redaction паролей, correlation_id) в `api/routes_screen.py`; UI ScreenTab (R-088 индикатор/violations + R-089 «что видит агент») + `src/types/index.ts`; `tests/test_screen_guardrails.py` + `tests/test_screen_read_context.py`; `.gitignore`, `docs/SCREEN_AUTOMATION.md` §10, `docs/SANDBOX.md`, ROADMAP §8.5 R-088/R-089 → DONE + §13; версия НЕ повышена.
## v3.19.24 Model — 29.11.2026 — локальный патч: MD-таб, порядок и описания документов (R-169)

- **R-169 (DOC-04) DONE** — поправка к v3.19.23: на кнопках MD-таба снова имя файла + короткое описание (как было). Порядок списка: важные документы первыми (`README.md`, `ROADMAP_CONSOLIDATED.md`, `ROADMAP_ARCHIVE.md`, `HANDOFF.md`, `ARCHITECTURE.md`, `USER_GUIDE.md`, `CHANGELOG.md`, `NEW_FEATURES.md`), файлы аудита `docs/AUDIT_*` — в конце; кураторские описания для всех документов в `_MD_LIST_DESC` (`GET /api/docs/list`, fallback — первая строка файла).
- **Roadmap**: ревью обновлено — актуальный план в §8.4–§8.6 (R-082/R-084, R-087..R-089, R-090..R-094) + открытый R-065; выполненное — в ROADMAP_ARCHIVE.md; §3.15 + §13 RELEASE-3.19.24.
- **Проверка**: pytest (локально, без ollama/nicegui-модулей), `npm run typecheck`, `npm run build` — чисто; `tests/test_docs_list.py` расширен (порядок featured/аудиты, кураторские описания).

## v3.19.23 Model — 29.11.2026 — локальный патч: MD-таб, динамический список документов (R-168)

- **R-168 (DOC-03) DONE** — MD-таб: динамический список всех MD-документов (корень `*.md` + `docs/*.md`) через `GET /api/docs/list` (title из первого `# `, описание из первой непустой строки, README.md первым, `docs/ROADMAP.md` помечен deprecated); фронт — `listMdDocs()` в `src/services/api.ts`, MDTab грузит список через API со статичным fallback (`mdFiles`), `docs/ROADMAP.md` из fallback убран.
- **Документация**: ссылки на устаревший `docs/ROADMAP.md` в HANDOFF.md / README.md / ARCHITECTURE.md / OPERATIONS.md заменены на `ROADMAP_CONSOLIDATED.md` (+ `ROADMAP_ARCHIVE.md`); сам `docs/ROADMAP.md` остаётся в репо (его читает AI-04 bootstrap).
- **Проверка**: pytest (локально, без ollama/nicegui-модулей), `npm run typecheck`, `npm run build` — чисто; новый `tests/test_docs_list.py` для `/api/docs/list`.

## v3.19.22 Model — 29.11.2026 — wave 3 (lane14–lane18), PR #139–#143

**Lane14 SKILL-IMPORT (PR #141, issue #134): R-076 → DONE** — импорт skill-пакетов без доверия к коду: `core/skills/import_guard.py` (diff/rev/validate, подпись+hash в манифесте, injection fail closed); фиксы аудита R-067 в core/skills.
**Lane15 MCP-SERVER (PR #140, issue #135): R-079 → DONE** — drmAIcu как MCP-сервер: `core/mcp/capability_export.py`, экспорт только READ (diagnostics/updates/repos); фикс stdio: ASCII-safe JSON-RPC (`ensure_ascii=True` + utf-8 reconfigure) — cp1252 Windows CI падал UnicodeEncodeError.
**Lane16 VOICE (PR #139, issue #136): R-080/R-081/R-083 → DONE** — `core/voice/stt_audit.py` (аудит локального STT), `channel.py` (VAD/PTT, индикация, 100% локально), `tts.py` (локальный TTS-ответ).
**Lane18 SCREEN-UIA (PR #143, issue #138): R-085/R-086 → DONE** — `core/screen/uia_audit.py` (матрица приложение→UIA), `index.py` (vision-контур + индексация экрана).
**Lane17 LOCAL-CORE (PR #142, issue #137): R-069..R-072 → DONE; ADR-09 → ACCEPTED** — `core/providers_profile.py`, `core/model_registry.py`, `agent_engine.py`, `core/router/matrix.py`; политика «локально по умолчанию, облако — явный opt-in».
- **Аудиты закрыты**: R-066/R-067/R-068 → DONE (отчёты `docs/AUDIT_*.md`, v3.19.20).
- **Проверка**: pytest 809 passed (локально; ollama/nicegui-модули — в CI), typecheck/build чисто.

## v.3.19.21 Model — 29.11.2026 — UX wave 2 (R-163..R-167, сводка владельцем)

**R-163 · MD-таб**: список документов слева + просмотр справа, дефолт README.md, фикс размера шрифта (inline на .prose) + A−/A+ + select, подсказки — `src/components/tabs/MDTab.tsx`.
- **R-164 · fix-backends**: `POST /api/screen/fix-backends` (pip install mss/pillow/pyautogui + re-probe) + кнопка «🔧 Решить проблему» в ScreenTab — `api/routes_screen.py`.
- **R-165 · cleanup v2**: `POST /api/project/cleanup-v2/{scan,apply}` — скан runtime-зон (__pycache__, *.tmp, data/**/.backups, parked), safe-delete → project_archive/cleanup-<stamp>/ (восстановимо), review для спорного; панель в «Файлы» — `api/routes_project.py`, `ProjectTab.tsx`, `useProject.ts`.
- **R-166 · docs review**: выполненное вынесено в `docs/ROADMAP_ARCHIVE.md`, ROADMAP_CONSOLIDATED оставлен актуальный план; HANDOFF/ARCHITECTURE/USER_GUIDE обновлены.
- **R-167 · UI proposals**: 3 варианта редизайна изображениями — `docs/UI_PROPOSALS.md` + `docs/ui-proposals/*.svg`.
- **Тесты**: `tests/test_cleanup_v2.py` (5), `tests/test_screen_fix_backends.py` (3); roadmap-ассерты переведены на ROADMAP_ARCHIVE.md.
- **Проверка**: pytest (локально все кроме ollama/nicegui-модулей), `npm run typecheck`, `npm run build` — чисто.

## v.3.19.20 Model — 29.11.2026 — wave 2 (lane9–lane13), PR #129–#133

### Lane10 AUDIT — PR #129, issue #125, ветка `vibe/lane10-audit-phase0-df2011`
Аудит Phase 0 (§8.1, R-066/R-067/R-068): отчёты `docs/AUDIT_PROVIDERS.md`, `docs/AUDIT_GATEWAY.md`, `docs/AUDIT_MCP.md` + инвариант-тесты `core/audit/` (`tests/test_audit_lane10.py`). Код не менялся.

### Lane11 UPD-07 — PR #130, issue #126, ветка `vibe/lane11-upd07-orphan-tmp-df2011` — R-162 DONE
- **R-162 · UPD-07 (P2)**: `core/updater/manager.py` — `_load_journal(auto_clean_orphan_tmp=True)`: если `journal.json.tmp` существует и state терминальный (`IDLE`/`COMPLETED`/`FAILED`; при отсутствии `journal.json` — state из самого tmp, иначе `IDLE`), orphan tmp удаляется (`_remove_orphan_tmp`), в journal пишется событие `event: orphan_tmp_removed`, в core.obs — `emit` + counter `updater.orphan_tmp_removed`; при mid-operation state блокировка 423 `journal_temp_orphan` сохраняется (recovery flow). Read-only `diagnostics`/`overview` tmp не чистят (`auto_clean_orphan_tmp=False`).
- **Тесты**: новый `tests/test_updater_orphan_tmp.py` (приёмка: tmp+COMPLETED → автоснос и операция идёт; tmp+APPLYING → 423 сохраняется; tmp+IDLE → автоснос; только tmp без journal.json → автоснос, journal создаётся IDLE; tmp с mid-operation state → 423; diagnostics read-only; метрика core.obs). Все существующие тесты updater зелёные.
- **Доки**: ROADMAP_CONSOLIDATED §3 новый подраздел `### 3.12` (R-162 DONE) + §13 append LANE11-UPD07; `docs/UPDATE_MANAGER.md` — auto-recovery orphan tmp. Backup refs/stash и механика apply/recover НЕ менялись; `version.py`/`package.json`/`README.md` не тронуты — релиз v3.19.20 после merge lane11.

### Lane12 SKILL2 — PR #132, issue #127, ветка `vibe/lane12-skill2-r074-r075-df2011`
**Lane12 SKILL2 (R-074/R-075) — DONE** — контракт скилла v2 + файловые скиллы в границах FILE-01:
- **R-074 SKILL-02 (contract v2)**: `core/skills/contract_v2.py` — ID, версия, класс доступа READ/WRITE/CRITICAL, schema-validated params; валидация при загрузке fail closed; миграция v1→v2 + обратная совместимость (v1 грузится как format 1.0, access резолвится из permission level gateway); регистрация в Gateway как capability — единый exec (`manager.exec_capability`), без второго механизма исполнения; `GET /api/skills/contract`; UI: access-бейдж в списке capabilities.
- **R-075 SKILL-03 (file skills)**: `core/skills/fileskill.py` — `files.read/list/search` (чтение/обзор/поиск) и `files.write`/`files.delete` строго в границах FILE-01: safe_path-confinement (no symlink-escape, fail closed), symlink/reparse = keep (не читаются/не пишутся/не удаляются через API), critical/system = CRITICAL, секреты `data/plugins/secrets/` не читаются; WRITE — только через single-use confirmation token (TTL 15 мин, params-hash, R-018); delete = CRITICAL; `expected_sha` integrity; `POST /api/skills/files/*`; панель «Файлы (FILE-01)» в SkillsTab.
- **Marketplace (ADR-07)**: rev/validate обязателен для file-скиллов — unsigned local create/update/import с `files.*` → `marketplace_required` (fail closed); signed install (подпись + revocation + sandbox) — ок.
- **Файлы**: новые `core/skills/contract_v2.py`, `core/skills/fileskill.py`, `tests/test_skills_contract_v2.py`, `tests/test_skills_fileskill.py` (24); расширения `core/skills/{manager,models,marketplace}.py`, `api/routes_skills.py`, `src/types/index.ts`, `src/services/skills.ts`, `src/hooks/useSkills.ts`, `src/components/tabs/SkillsTab.tsx`, `docs/SKILLS.md` §7; ROADMAP_CONSOLIDATED §8.3 R-074/R-075 → DONE + §13 LANE12-SKILL2. **Версия НЕ повышена** — запрещённая зона lane12; релиз v3.19.20 после merge (владелец релиза).
- **Проверка**: `python -m pytest tests/test_skills_contract_v2.py tests/test_skills_fileskill.py tests/test_skills_*.py -q` (81 passed), полный suite без регрессий, `npm run typecheck` + `npm run build` — зелёные; CI зелёный (pytest ubuntu+windows + typecheck/build).


### Lane13 MCP2 — PR #133, issue #128, ветка `vibe/lane13-mcp2-external-df2011`
- **R-077/R-078 DONE** — внешние MCP-серверы (stdio + HTTP/SSE): новый `core/mcp/external.py` — `data/mcp/servers.json` в STORAGE_CONTRACT §8.1 envelope `{owner: "mcp", schema_version: 1, data: {servers}}` (atomic write, fail closed на unknown schema_version, legacy-чтение + миграция при записи); секреты ТОЛЬКО через `core/plugins/secrets.py` (`McpSecrets`, `data/plugins/secrets/mcp.<sid>.secrets.json`, 0600) — env/headers `{"secret": "NAME"}`/`${NAME}` резолвятся сначала из secrets store, затем из OS env, redaction SEC-02 в логах/API (`***`, ключи только); `ExternalServerOps`: upsert/remove/enabled/restart/health_all + secrets (write-only).
- `core/mcp/client.py`: load/save поверх envelope, secrets-aware `_resolved_env` (resolver), `_resolved_headers` для HTTP, `health_all()`/`restart_server()`, `secrets_keys` в `list_servers`, redaction `last_error`; `core/mcp/transports.py`: `validate_mcp_url(url, allowed_hosts)` (SSRF-guard `guards.validate_url` + loopback-only + allowlist при наличии), `HttpTransport(headers)`; `core/mcp/auth.py`: `sanitize_env(..., resolver=...)`, redaction `headers` в `redacted_server_cfg`.
- **REST** `api/routes_mcp.py` (роутер уже в ALL_ROUTERS): read-only `GET /api/mcp/health`, `GET /api/mcp/servers/{sid}/secrets` (keys only); mutating под origin-guard SEC-01: `POST /api/mcp/servers` (upsert, envelope), `DELETE /api/mcp/servers/{sid}`, `POST /api/mcp/servers/{sid}/restart`, `POST /api/mcp/servers/{sid}/secrets` (write-only), `DELETE /api/mcp/servers/{sid}/secrets/{key}`.
- **UI**: `McpTab.tsx` — таблица внешних серверов (start/stop/restart/health, health-all из `/api/mcp/health`), секреты (keys + write-only форма), форма add/upsert сервера; `src/services/mcp.ts` (+7 функций), `src/types/index.ts` (`secrets_keys`, `McpHealthRow`, `McpServerUpsert`).
- **Файлы**: новые `core/mcp/external.py`, `tests/test_mcp_external.py` (9), `data/mcp/README.md`; расширены `core/mcp/{client,transports,auth,__init__}.py`, `api/routes_mcp.py`, `src/components/tabs/McpTab.tsx`, `src/services/mcp.ts`, `src/types/index.ts`, `.gitignore` (runtime `data/mcp/servers.json`/`*.tmp`, README в git), `docs/MCP_INTEGRATION.md` (§3 новые роуты, §7 external servers), `docs/ROADMAP_CONSOLIDATED.md` (§8.3 R-077/R-078 → DONE + §13 LANE13-MCP2).
- **Версия НЕ повышена** (релиз v3.19.20 — после merge lane10/lane11/lane12); проверка: `pytest tests/test_mcp_* tests/test_docs_hygiene.py` green, `npm run typecheck` + `npm run build` green.
### Lane9 AUTO — PR #131, issue #124, ветка `vibe/lane9-auto-phase-e-df2011`
**Lane9 AUTO (R-064 AUTO-01) → DONE** — автономный долгий цикл поверх vibe + council + checkpoint (R-054..R-059): задача → план → шаги → self-check → продолжение.
- **R-064 AUTO-01 DONE**: `core/vibe/auto.py` — `AutoLoop`: план (LLM-планировщик → JSON-массив подзадач, deterministic fallback) → каждый шаг = `VibeLoop.run` (generate → preview → self-check → [apply]) → при упавшем/спорном шаге council R-057 (`run_council`, только вызов) → checkpoint R-058 после каждого шага → продолжение; kill-switch `stop(cycle_id)`/`kill_all()` (persisted флаг + in-memory event, остановка между шагами, статус `killed`, journal `vibe.auto.kill`); лимиты `max_tasks`/`max_hours`/`max_tasks_per_hour` → `limit_reached`; метрика `auto_loop_tasks_per_hour` (gauge `core/obs` + `GET /api/vibe/auto/metrics`), counters, journal `vibe.auto.*` (redaction SEC-02); CRITICAL-шаг ТОЛЬКО со single-use token (TTL 15 мин, params-hash — семантика Capability Gateway R-018) — без валидного токена не выполняется (fail closed), цикл в `awaiting_confirmation`, `resume(cycle_id, confirmation_token=...)` применяет шаг и продолжает; kill -9 → resume читает последний checkpoint с диска (`data/vibe/auto/checkpoints/<cycle_id>.json`) и продолжает цикл с последней контрольной точки.
- **REST** (`api/routes_vibe.py`, роутер уже в ALL_ROUTERS): read-only `GET /api/vibe/auto`, `/auto/cycles`, `/auto/cycles/{id}`, `/auto/journal`, `/auto/metrics`; mutating POST `/api/vibe/auto/start`, `/api/vibe/auto/kill`, `/api/vibe/auto/{cycle_id}/stop`, `/api/vibe/auto/{cycle_id}/resume` — под глобальным `local_origin_guard` (SEC-01).
- **UI**: секция «AUTO (R-064)» в `src/components/tabs/VibeTab.tsx` (задача, лимиты, apply/council, запуск background, список циклов, Stop/Resume/Kill all, чип `tasks/h`) + типы `src/types/index.ts` (`VibeAutoCycle` и др.).
- **Файлы**: новые `core/vibe/auto.py`, `data/vibe/auto/README.md` (runtime state/journal/confirmations/checkpoints — в `.gitignore`), `tests/test_vibe_auto.py` (15: моки LLM/deterministic fixtures — kill-switch, лимиты, `auto_loop_tasks_per_hour`, CRITICAL token (без валидного не выполняется), kill -9 → resume продолжает цикл, council retry/abort, e2e REST incl. origin-guard 403); `docs/VIBE.md` §10; ROADMAP_CONSOLIDATED §7 R-064 → DONE + §13 LANE9-AUTO. Запретные зоны не тронуты (`core/agents/**` — только вызов `run_council`; `version.py`/`package.json`/`main.py`/`guards.py` — нет).
- **Проверка**: `python -m pytest tests/test_vibe_auto.py -q` (15 passed) + полный `pytest tests -q` зелёный, `npm run typecheck`, `npm run build` — зелёные.


## v.3.19.19 Model — 28.11.2026 — Phase D + MKT (lane5–lane8), PR #120–#123

### Lane5 SANDBOX — PR #123, issue #116, ветка `vibe/lane5-sandbox-df2011`
**Lane5 SANDBOX (R-060/R-061) — DONE** — OS-sandbox сторонних Python-плагинов и MCP-servers:
- **R-060 SANDBOX-01 (Windows, P1)**: `core/sandbox/windows.py` — AppContainer (`CreateAppContainerToken` + `CreateProcessWithTokenW`, без internetClient при deny-сети) / restricted token (`DISABLE_MAX_PRIVILEGES`);
- **R-061 SANDBOX-02 (Linux, P2)**: `core/sandbox/linux.py` — namespaces (`unshare` user/mount/pid/uts/ipc + net при deny-сети) + seccomp BPF denylist через `prctl(PR_SET_NO_NEW_PRIVS, PR_SET_SECCOMP)`;
- **Контракт lane8** (`core/sandbox/__init__.py`): `verify_package(path) -> {ok, reason, signer, hash}` — fail closed при любой ошибке; `SandboxPolicy` (allowlist сети/файлов default-deny, `data/sandbox/policy.json` envelope STORAGE_CONTRACT §8.1); `check_runtime()` — какой sandbox доступен на текущей ОС;
- **Метрика**: `sandbox_violations_blocked` (OBS-01) + journal `data/sandbox/violations.jsonl` (redaction SEC-02, cap 5 МБ) — `core/sandbox/violations.py`;
- **REST**: `api/routes_sandbox.py` (+1 строка `ALL_ROUTERS`) — read-only `/api/sandbox/{status,policy,violations,metrics}`, mutating POST `/api/sandbox/{verify,check,policy/allow}` (origin-guard SEC-01; CRITICAL policy/allow — single-use confirmation token TTL 15 мин, R-018);
- **UI**: `SandboxTab.tsx` + TabId `sandbox` + App.tsx + Header.tsx (🛡️);
- **Интеграция**: `core/plugins/worker_process.py` (worker в sandbox по `policy.workers[plugin_id].enabled`, fail closed) + `core/plugins/permissions.py` (`sandbox.net.<host>`/`sandbox.fs.<path>` → allowlist);
- **Файлы**: `core/sandbox/{__init__,policy,windows,linux,violations}.py`, `data/sandbox/README.md` + .gitignore runtime, `docs/SANDBOX.md`, `tests/test_sandbox_{core,windows,linux,api,ui}.py`; ROADMAP_CONSOLIDATED §6 R-060/R-061 → DONE + §13 LANE5-SANDBOX.
### Lane6 COUNCIL — PR #121, issue #117, ветка `vibe/lane6-council-phase-d-df2011`
**Lane6 COUNCIL (R-057/R-059) → DONE** — multi-agent council поверх AI-03 (R-020) + Event Bus (inter-agent messaging); council-раунды на small локальной модели через `core/router` (read-only), финальный вердикт judge — на large.
- **R-057 AGENT-01 (council)**: `core/agents/council.py` — `run_council(task, agents, judge_model=None) -> {verdict, votes, provenance}` + `stream_council` (SSE: status/round_start/agent_done/round/vote/judge_verdict/meta/done); раунды спора + голосование на small модели (router lookup, fallback `ollama/qwen2.5-coder:1.5b`), judge на large (`judge_model`: None | `provider/model` | dict); `core/agents/provenance.py` — prompt/verdict sha256, agent-ref, votes, build_provenance (кто что предложил, какой вердикт); `core/agents/__init__.py`.
- **R-059 AGENT-03 (Event Bus)**: `core/agents/events.py` — `EventBus`: allowlist `plan.created, step.started, tool.call, tool.result, file.diff, screen.snapshot, router.switch, quota.warning, confirm.request, error, done` + `council.*`; `emit(event, payload)`, `subscribe(pattern='*' | exact | 'prefix.*')`, ring buffer retention (1000/6ч), append-only JSONL `data/agents/events.jsonl` (redaction SEC-02, cap 5 МБ, symlink→skip, best-effort), эмит в `core/obs` read-only (`agent.event`, `agents.event`, correlation IDs).
- **REST** (`api/routes_agents.py`, расширение AI-03; новый роутер не нужен): `POST /api/agents/council` (SSE, mutating → origin-guard SEC-01; meta → `_record_run('council', provenance)` → `GET /api/agents/runs`), read-only `GET /api/agents/events` (ring + journal + stats), SSE `GET /api/agents/events/stream` (replay + live, max_events/max_wait_sec).
- **UI** (`src/components/tabs/AgentsTab.tsx`, поверх AI-03): панель «Council Phase D» (задача + раунды → SSE: голоса, вердикт, provenance) + панель «Event Bus — live trace» (polling `/api/agents/events`); RunsPanel: council-раунды/голоса для `provenance.council === 'phase-d'`.
- **Файлы**: новые `core/agents/{__init__,events,provenance,council}.py`, `data/agents/README.md` (runtime `events.jsonl`/`*.tmp` — в `.gitignore`), `docs/AGENTS_COUNCIL.md`, `tests/test_agents_{events,council,api,ui}.py` (моки LLM / deterministic fixtures, EventBus на tmp_path, e2e REST slim без nicegui, origin-guard 403, journal council-раундов).
- **Доки**: `docs/ROADMAP_CONSOLIDATED.md` §6 R-057/R-059 PROPOSED→DONE (lane6, issue #117) + §13 append LANE6-COUNCIL; этот CHANGELOG append (CRLF). `version.py`/`package.json` НЕ тронуты — bump версии делает владелец релиза (v3.19.19 после merge lane5/lane7).
- **Проверка**: `python -m pytest tests -q` (новые test_agents_*: 22+), `npm run typecheck`, `npm run build`; CI зелёный (pytest ubuntu+windows + typecheck/build).
### Lane7 LOOPS — PR #122, issue #118, ветка `vibe/lane7-loops-phase-d-df2011`
**Lane7 LOOPS (R-058 AGENT-02) → DONE** — checkpoint/resume для long-running agent loops: kill -9 → resume продолжает с последней контрольной точки, а не с начала:
- **R-058 DONE**: `core/vibe/checkpoint.py` — `save_checkpoint(run_id, step, state)` / `load_checkpoint(run_id) -> dict | None` / `list_checkpoints()`; per-run checkpoint-файлы `data/vibe/checkpoints/<run_id>.json` (в `.gitignore`): STORAGE_CONTRACT §8.1 envelope `{owner, schema_version, data}`, atomic write (tmp O_EXCL|O_NOFOLLOW → fsync → os.replace → fsync dir), fail closed на unknown schema_version (no downgrade), path traversal в run_id → отказ.
- `core/vibe/loop.py` — checkpoint после каждого шага (state.json + per-run checkpoint); `resume()` читает последний checkpoint с диска и восстанавливает run даже при потере state.json; `POST /api/vibe/runs/{id}/resume` принимает опциональный `confirmation_token` (CRITICAL apply по-прежнему требует свежий single-use token — семантика Capability Gateway сохранена).
- REST `api/routes_vibe.py`: read-only `GET /api/vibe/checkpoints`, run detail + `checkpoint`; UI `src/components/tabs/VibeTab.tsx` — статус run, кнопка Resume, ckpt-чип в деталях run.
- Тесты `tests/test_vibe_checkpoint.py` (16): kill -9 → resume (эмуляция падения: checkpoint на диске → новый «процесс» → resume, в т.ч. с потерянным state.json), checkpoint после каждого шага, atomic write (fsync, tmp не остаётся), envelope fail closed, CRITICAL resume со свежим token, e2e REST. Full suite: 868 passed, 3 skipped.
- Docs: ROADMAP_CONSOLIDATED §6 R-058 → DONE + §13 LANE7-LOOPS; `docs/VIBE.md` §5/§6/§9; `data/vibe/README.md`. Версия НЕ повышена (запрещённая зона lane7; релиз v3.19.19 — после merge lane6 council + lane8).

### Lane8 MKT — PR #120, issue #119, ветка `vibe/lane8-mkt-phase-e-df2011`
**Lane8 MKT (issue #119, ветка `vibe/lane8-mkt-phase-e-df2011`, draft PR): R-062/R-063 → DONE**
- **R-062 MKT-01 DONE** — локальный маркетплейс пакетов навыков с подписью: `core/skills/marketplace.py` (`sign_package`/`verify_package_manifest`/`install_package`/`revoke` — HMAC-SHA256 + content hash в `manifest.json` пакета, dir/.zip; fail closed: неподписанный/повреждённый пакет не ставится, rev/validate обязателен), `SkillManager.install_marketplace_package` (проверка подписи ДО распаковки в data/skills), sandbox-контракт lane5 `core.sandbox.verify_package` (lazy-import, fail closed `sandbox_unavailable` если модуль недоступен), `data/skills/marketplace/` (index.json/revoked.json/audit.jsonl/keys/ — в .gitignore, в git только README), `docs/MARKETPLACE.md`.
- **R-063 MKT-02 DONE** — provenance & supply-chain: `core/skills/provenance.py` (append-only audit.jsonl: кто signer/key_id/author, откуда source, как проверено alg+hash+sha256+sandbox; chain(package_id)); revocation: revoked-лист, revoked-пакет не ставится и удаляется из индекса + установленный навык удаляется из data/skills (rev-бэкап).
- **REST**: `api/routes_skills_marketplace.py` (+1 роутер в `ALL_ROUTERS` перед skills_router, main.py не меняется) — GET `/api/skills/marketplace{,/revoked,/audit,/chain/{id}}`, POST `/api/skills/marketplace/{sign,verify,install,revoke}` (mutating — под origin-guard SEC-01, 403 без Origin); guard lane3 ADR-07 (`test_no_publication_surface`) не тронут.
- **UI**: секция «Маркетплейс пакетов» в `src/components/tabs/SkillsTab.tsx` (+ `useSkills`: mkt/mktAudit/mktSign/mktVerify/mktInstall/mktRevoke, `src/services/skills.ts`, типы в `src/types/index.ts`).
- **Без публикации v1.0 (ADR-07)**: только локальный импорт из папки/.zip, никаких внешних URL (SSRF-guard); R-065 исключён (DEFERRED per ADR-08), R-064 — следующая волна после Phase D.
- **Документация**: `docs/MARKETPLACE.md` (новый), ROADMAP_CONSOLIDATED §7 R-062/R-063 → DONE + запись §13 LANE8-MKT. **Версия НЕ повышена** — релиз v3.19.19 за владельцем после merge lane5–lane7.
- **Тесты**: `tests/test_skills_marketplace.py` (21: sign/verify dir+zip, fail closed, sandbox-контракт, revocation, provenance/audit, e2e REST + origin-guard); локально `pytest` зелёный, `npm run typecheck` + `npm run build` зелёные.


## v.3.19.18 Model — 28.11.2026 — Phase C (lane4), PR #111–#115: SCREEN + ROUTER/FAILOVER + VIBE

**Lane4 SCREEN-CAP (PR #111, issue #106): R-046/R-047 → DONE**

**Lane4 SCREEN-CAP (R-046/R-047) → DONE** — захват экрана + локальная vision + OCR, local-first, облако — нет:
- **R-046 SCREEN-01 (capture + local VLM)**: `core/screen/capture.py` — `capture(monitor=0) -> {png, width, height, at}`, цепочка mss→PIL.ImageGrab→pyautogui (lazy), stdlib-PNG энкодер (zlib), кэш `data/screen/shots/` (retention MAX_SHOTS=20); `core/screen/vision.py` — `describe(image_png, prompt, model=None) -> {text, elements[bbox 0..1], model, vram_mb}`, VLM tiers small/large (qwen2-vl-2b/7b-instruct, альтернатива llava-next) через локальный Ollama, VRAM-aware `pick_tier` + eviction/unload (`keep_alive=0`) при VRAM ≥ 85%, gauge `screen.vram.utilization` (приёмка: vram_budget_utilization < 85% sustained), модель грузится лениво при первом вызове.
- **R-047 SCREEN-02 (OCR)**: `core/screen/ocr.py` — `ocr(image_png) -> {text, engine, boxes}`, цепочка Tesseract CLI (`-l rus+eng`, TSV→боксы) → PaddleOCR (lazy), `cer()` для приёмки RU/EN, counters `screen.ocr.runs`.
- **REST**: `api/routes_screen.py` (+1 строка `ALL_ROUTERS` в `api/__init__.py`) — read-only `/api/screen/{status,models,metrics,journal,shots,shot}` (shot — image/png), mutating POST `/api/screen/{capture,describe,ocr}` под origin-guard SEC-01; метрики RAM/VRAM + screen.* в OBS-01, correlation IDs.
- **UI**: `src/components/tabs/ScreenTab.tsx` + `TabId 'screen'` в `src/types/index.ts` + таб в `src/App.tsx` + кнопка «Экран» в `Header.tsx` + typed-контракты.
- **Данные/доки**: `data/screen/{README.md,models.json}` (каталог; shots/models/journal/config — в `.gitignore`), `docs/SCREEN.md`, `docs/ROADMAP_CONSOLIDATED.md` §5.1 R-046/R-047 → DONE + запись в §13.
- **Тесты**: `tests/test_screen_{capture,vision,ocr,api}.py` (34) — моки/fixtures (shot_factory, http_post/get, runner/paddle_factory), e2e REST в slim-окружении без nicegui, без скачивания моделей; полный suite: 658 passed, 3 skipped; `npm run typecheck` + `npm run build` зелёные. Версия НЕ повышена (запрещённая зона lane4).


**Lane4 SCREEN-AUTO (PR #114, issue #107): R-048/R-049 → DONE**

**Lane4 SCREEN-AUTO (R-048/R-049) → DONE** — OS-автоматизация UIA-first + vision-fallback + CRITICAL visual gate.
- **R-048 SCREEN-03 (OS automation layer)**: `core/screen/automation.py` — UIA-first (comtypes UIAutomationClient, Windows) → vision-fallback (`core.screen.capture`+`core.screen.vision`, контракт SCREEN-CAP issue #106) → raw coordinates (pyautogui/pyperclip, lazy, FAILSAFE); каждое действие — capability `screen.*` через Capability Gateway R-018 (WRITE→confirmation_required, `screen.delete` CRITICAL→single-use token TTL 15 мин); batch-цепочка = WRITE (только после подтверждения, fail-fast, abort-flag), автономный режим отклоняется (`autonomous_disabled`); bounds-check координат, throttle, журнал `data/screen/automation.jsonl` (redaction SEC-02, без содержимого ввода), метрики `screen.action.*` в core/obs.
- **R-049 SCREEN-04 (visual validation gate)**: `core/screen/gate.py` — VLM pre-check перед CRITICAL (capture→vision, fail-closed при недоступном vision), сопоставление цели по name/role/bbox, wrong-element → blocked; gauge `screen.computer_use_success_rate` + counters `screen.gate.check:*` (цель Phase C ≥ 60%).
- **Состав**: `core/screen/{automation,gate}.py` (новые; `capture/vision/ocr/__init__` — владелец lane4 SCREEN-CAP issue #106, не тронуты), `api/routes_screen_auto.py` (+1 строка в `api/__init__.py` ALL_ROUTERS), `src/components/tabs/AutoTab.tsx` + TabId `auto` в `src/types/index.ts` + `App.tsx` + кнопка в `Header.tsx`, `data/screen/` runtime в `.gitignore`, `docs/SCREEN_AUTOMATION.md`, `tests/test_screen_auto_{gate,automation,api}.py` (56, моки UIA/vision/input, настоящий CapabilityGateway для confirmation-flow).
- ROADMAP_CONSOLIDATED §5.1: R-048/R-049 → DONE + журнал §13 LANE4-SCREEN-AUTO. Безопасность: любое действие вне окна drmAIcu — только после явного confirmation (CRITICAL — token); логи с redaction; координаты из vision валидируются в пределах экрана.
- **Проверка**: `python -m pytest tests -q` (682 passed, 1 skipped), `npm run typecheck`, `npm run build`; CI зелёный (pytest ubuntu+windows + typecheck/build).


**Lane4 ROUTER (PR #112, issue #108): R-050/R-051 → DONE**

- R-050 (LLM-ROUTER-01) DONE — capability matrix `core/router/matrix.py`: `lookup(task)` ≤ 5 мс (in-memory), local-first (ADR-12), фильтры capability/context/VRAM/cloud-quota, `record_result` auto-update success-rate; matrix cache `data/router/matrix.json` (envelope STORAGE_CONTRACT §8.1, atomic replace, fail closed).
- R-051 (LLM-ROUTER-02) DONE — cloud quota tracker `core/router/quota.py`: per-provider free-tier лимиты (Groq 30k tok/h + 14.4k req/day, OpenRouter/Gemini/HF free, Together), hard-stop по daily cost cap без silent paid-fallback, auto-refresh из rate-limit headers (ADR-16); state `data/router/quota.json` (envelope); секреты — только OS credential store (SEC-02), в файлах/логах их нет.
- REST `api/routes_router.py` (`/api/router/status|matrix|lookup|result|sync|quota|quota/{provider}|quota/consume|quota/headers|quota/reset`) + одна строка в `api/__init__.py` ALL_ROUTERS; mutating POST под глобальным local_origin_guard (SEC-01).
- UI: `src/components/tabs/RouterTab.tsx` + TabId `router` + кнопка «Роутер» в Header; типы в `src/types/index.ts`.
- Метрики core/obs: router.lookup, router.lookup_ms.last, router.result, router.local_model_utilization_rate, router.quota.consume, router.quota.hard_stop, router.quota.burn_tokens_per_hour.<provider>.
- Тесты `tests/test_router_matrix.py` + `test_router_quota.py` + `test_router_api.py` (44): fake-server (норма/пустой/битый JSON/таймаут/SSRF), без реальных облачных вызовов; guard-тесты origin_required.
- Документация: `docs/ROUTER.md`, `data/router/README.md`, ROADMAP_CONSOLIDATED §5.2 R-050/R-051 → DONE + §13 LANE4-ROUTER.
- R-052/R-053 (failover chain, триггер 429-only) — отдельная lane4 FAILOVER (core/router/failover.py, triggers.py), вне этого PR.


**Lane4 FAILOVER (PR #115, issue #109): R-052/R-053 → DONE**

**Lane4 FAILOVER (R-052/R-053) → DONE** — failover-цепочка local → cloud free → cloud paid, триггер переключения ТОЛЬКО cloud quota 429 (ADR-12 §12.1, вариант A; никаких эвристик, никакого YAML-fallback-списка):
- **R-052 LLM-ROUTER-03 (failover chain)**: `core/router/failover.py` — цепочка local → cloud free → cloud paid (paid ТОЛЬКО при явном opt-in consent, по умолчанию ВЫКЛ, нет silent fallback), circuit breaker per hop (cooldown 60 с, max_hops 3), видимый журнал переключений `data/router/journal.jsonl` (redaction SEC-02) + события/counters `router.*` в core/obs с correlation IDs (OBS-01); поверх контрактов lane4 ROUTER #108 (`matrix.lookup/record_result`, `quota.remaining/consume` — ленивый опциональный import, matrix.py/quota.py не тронуты).
- **R-053 LLM-ROUTER-04 (429-only)**: `core/router/triggers.py` — `classify_error()` → `quota_429` только при HTTP 429; timeout/abort/5xx/context_overflow/текст без статуса — переключения НЕТ; rate-limit headers (retry-after, x-ratelimit-*) в журнале; приёмка `router explain` = `GET /api/failover/explain` (куда и почему уйдёт запрос).
- REST `api/routes_failover.py` (+1 строка `ALL_ROUTERS` в api/__init__.py; main.py не меняется): read-only GET /api/failover/{status,explain,metrics,journal}; mutating POST /api/failover/{simulate,run,paid-consent,reset-breakers} под origin-guard SEC-01 (403 без Origin; видны в /api/security/audit).
- UI: вкладка «Роутер» (`src/components/tabs/FailoverTab.tsx`, TabId `failover` в types/index.ts, таб в App.tsx, кнопка в Header.tsx) — цепочка hops с tier/breaker/reason, политика 429-only, consent на paid, симуляция (429→switch, timeout/500→no switch, все 429→exhausted), метрики router.*, журнал.
- Файлы: `core/router/{__init__,triggers,failover}.py`, `api/routes_failover.py`, `src/components/tabs/FailoverTab.tsx`, seed `data/router/{README.md,providers.json}` (runtime config/consent/journal/keys — в .gitignore), `docs/FAILOVER.md`, `tests/test_failover_{triggers,chain,api,ui}.py` (fake-провайдеры: 429/timeout/abort/5xx; e2e REST slim без nicegui).
- Безопасность: все исходящие URL — через `guards.validate_url` (SSRF SEC-01); ключи — только env `DRMAICU_<PROVIDER>_API_KEY` / OS credential store, не в git/journal/obs (SEC-02).
- ROADMAP_CONSOLIDATED §5.2: R-052/R-053 → DONE + §12.1 примечание о реализации + §13 append LANE4-FAILOVER. Версия не наращивается (владелец релиза: v3.19.18 после 5 lanes Phase C).
- Проверено локально: `python -m pytest tests -q`, `npm run typecheck`, `npm run build`; CI — green.


**Lane4 VIBE (PR #113, issue #110): R-054/R-055/R-056 → DONE**

- **R-054 VIBE-01 DONE**: vibe-coding loop `core/vibe/loop.py` — «задача → skill match (ленивая подгрузка) → route (core/router/matrix.py lazy) → генерация патча → preview → self-check (tsc/pytest на overlay через patch_engine) → apply ТОЛЬКО после подтверждения через PATCHMASTER» → checkpoint/resume (kill -9 → resume, state envelope STORAGE_CONTRACT §8.1); метрика vibe_first_iteration_success (цель ≥ 40%).
- **R-055 VIBE-02 DONE**: `core/vibe/orchestrator.py` — multi-model orchestration для длинных задач: план → генерация несколькими моделями → self-check → judge (#N, R-020) → merge; маршрутизация моделей внутри одной задачи.
- **R-056 VIBE-03 DONE**: `core/vibe/healing.py` — self-healing: auto-retry при падении тестов с другой моделью/промптом (сигналы self_check_failed / tool_call_invalid_x2 / user_thumbs_down), escalation после N подряд без участия пользователя.
- REST `api/routes_vibe.py` (+1 роутер в ALL_ROUTERS): GET /api/vibe{,/status,/runs,/runs/{id},/journal,/metrics}; POST /api/vibe/run, /runs/{id}/{resume,cancel,apply,confirm,feedback} — mutating под origin-guard SEC-01; CRITICAL apply — single-use confirmation token (TTL 15 мин, params-hash, replay → confirmation_invalid).
- UI: таб «Vibe» (`src/components/tabs/VibeTab.tsx`, TabId 'vibe', кнопка в Header.tsx, рендер в App.tsx); `data/vibe/` (в git только README, runtime в .gitignore); `docs/VIBE.md`; тесты `tests/test_vibe_*.py` (42, все внешние вызовы — моки).
- Проверено локально: pytest (vibe: 42 passed), `npm run typecheck`, `npm run build`. Версия НЕ bumpнута (владелец релиза). ROADMAP_CONSOLIDATED §5.3 R-054..R-056 → DONE + §13 LANE4-VIBE.

## v.3.19.17 Model — 28.11.2026 — hotfix(ui): навигация header больше не уходит за край экрана
## v.3.19.16 Model — 28.11.2026 — Phase B (lane3), PR #103–#105: VOICE + SKILL + MCP


**Lane3 VOICE (PR #103, issue #102): R-033..R-037 → DONE**

**Lane3 VOICE (R-033..R-037) → DONE** — голосовой интерфейс, local-first, VRAM-aware; облако только opt-in (R-037):
- **R-033 VOICE-01 (hybrid ASR)**: `core/voice/asr.py` — faster-whisper tiers small/medium/large, VRAM-aware выбор tier, LRU-eviction backend'ов при VRAM ≥ 85%, длинное аудио/низкая confidence → large-v3 (hybrid), `wer()`; метрики OBS `voice.asr.*`; POST /api/voice/transcribe.
- **R-034 VOICE-02 (VAD + PTT + wake word)**: `core/voice/vad.py` — energy-VAD (stdlib, PCM16), push-to-talk, openWakeWord lazy и ВЫКЛ по умолчанию; false-trigger counter `voice.vad.false_triggers`.
- **R-035 VOICE-03 (TTS local)**: `core/voice/tts.py` — Piper (Kokoro fallback), выбор голоса из `data/voice/models.json`, clamp скорости, строго offline, journal «что сказано», p95 gauge; POST /api/voice/synthesize.
- **R-036 VOICE-04 (voice loop)**: `core/voice/loop.py` — речь → ASR → intent → structured action через Capability Gateway R-018 (WRITE/CRITICAL → confirmation_required, явное подтверждение) → TTS-ответ; barge-in; e2e p50 gauge `voice.e2e_ms.p50` (цель ≤ 1500 мс); POST /api/voice/turn; `agent_engine.py` не менялся (gateway через api.shared.get_engine, lazy).
- **R-037 VOICE-05 (cloud ASR fallback)**: opt-in только через POST /api/voice/cloud-consent (consent.json, по умолчанию ВЫКЛ); SSRF-gate validate_url + запрет loopback/private; ключ — env/OS credential store, redaction + journal + counter `voice.asr.cloud`.
- Файлы: `core/voice/{__init__,store,asr,vad,tts,loop}.py`, `api/routes_voice.py` (+1 строка `ALL_ROUTERS` в `api/__init__.py`), `src/components/tabs/VoiceTab.tsx` + `TabId 'voice'` + tab в `App.tsx` + кнопка в `Header.tsx`, `data/voice/{README.md,models.json}` (бинарники/ключи/journal — в .gitignore), `docs/VOICE.md`, `tests/test_voice_{asr,vad,tts,loop,api}.py` (моки ASR/TTS, без скачиваний; e2e REST без nicegui).
- ROADMAP_CONSOLIDATED §4.1: R-033..R-037 → DONE + journal-строка LANE3-VOICE в §13. Версия не bump'ается (владелец релиза).
- Проверено локально: `python -m pytest tests -q` (555 passed, 3 skipped), `npm run typecheck`, `npm run build`, `npm run test:frontend`; CI — green.

**Lane3 MCP (PR #104, issue #101): R-042..R-045 → DONE**

- MCP-01 (R-042): MCP client adapter — `core/mcp/client.py`: внешние MCP-servers из `data/mcp/servers.json` (runtime, .gitignore) подключаются как capabilities `mcp.<server>.<tool>` в Capability Gateway (R-018); классификация read/write/critical (default CRITICAL, ADR-10); исполнение строго через Gateway — READ auto, WRITE/CRITICAL → confirmation single-use token TTL 15 мин; метрика mcp_tool_call_latency_p50 ≤ 150 мс (`GET /api/mcp/metrics`).
- MCP-02 (R-043): MCP server export — `core/mcp/server.py`: drmAIcu как MCP-server для IDE (Cursor/Claude Desktop/Cline) через stdio (`python -m core.mcp.server`) и streamable HTTP (`POST /api/mcp/rpc`, `GET /api/mcp/sse`); только READ capabilities на первом этапе; сниппет — `GET /api/mcp/export`.
- MCP-03 (R-044): transports — `core/mcp/transports.py`: stdio + SSE + streamable, launch/stop/health; SSRF: URL проходит guards.validate_url (SEC-01) + loopback-only для sse/streamable; изоляция секретов (env allowlist + резолв `${VAR}`/`{"secret": ...}` из OS env), redaction в логах (SEC-02); malformed-ответы → McpTransportError, ядро не падает.
- MCP-04 (R-045): auth & permission bridging — `core/mcp/auth.py`: единый identity `drmAIcu-local` (без секретов), sync permissions MCP↔Gateway (`PUT /api/mcp/permissions` → persist + re-register), threat-model (auth bridging / sync permissions / malicious MCP-server; mitigation SANDBOX-01/02, R-060/R-061, Phase D) в `docs/MCP_INTEGRATION.md`.
- REST `api/routes_mcp.py` (в ALL_ROUTERS): `/api/mcp/{overview,servers,servers/{id}/start|stop|health,tools,tools/call,permissions,export,metrics,rpc,sse,config-path}`; mutating /api/mcp/* под глобальным origin-guard SEC-01 (main.py).
- UI: таб «MCP» (`src/components/tabs/McpTab.tsx`, TabId `mcp` в `src/types/index.ts`, кнопка в Header, `src/services/mcp.ts`): серверы start/stop/health, tools с level/policy, вызов через Gateway с approve confirmation, permissions bridge, экспорт-конфиг IDE, метрики p50.
- Тесты: `tests/test_mcp_transports.py`, `tests/test_mcp_auth.py`, `tests/test_mcp_client.py`, `tests/test_mcp_server.py`, `tests/test_mcp_api.py` (34, fake stdio/HTTP MCP-server); `docs/MCP_INTEGRATION.md`; ROADMAP_CONSOLIDATED §4.3 R-042..R-045 → DONE + §13 LANE3-MCP.


**Lane3 SKILL (PR #105, issue #100): R-038..R-041 → DONE**

- SKILL-01 (R-038) DONE: markdown-first формат навыка — `data/skills/<name>/skill.md` (строгий frontmatter: name/version/description/author/capabilities) + `tool.schema.json`; schema validation при load (`core/skills/schema.py`); Python-плагины отдельным слоем (ADR-11); seed `data/skills/repo-status/`; `docs/SKILLS.md`.
- SKILL-02 (R-039) DONE: `core/skills/manager.py` — load + cache + hot-reload (сигнатуры mtime_ns,size); capabilities `<skill>.<cap>` только через Capability Gateway (`GET /api/skills/capabilities`, `POST /api/skills/exec` → PluginManager.exec); unknown/malformed/replay → структурные ошибки; метрика skill_execution_latency_p50 ≤ 200 ms (`/api/skills/metrics` + core/obs).
- SKILL-03 (R-040) DONE: UI-редактор .md-навыков — таб «Навыки» (`SkillsTab.tsx`, TabId `skills`, Header/App), превью capabilities, dry-run валидация, preview diff, rev-бэкапы + откат; REST в `api/routes_skills.py` (один роутер в ALL_ROUTERS).
- SKILL-04 (R-041) DONE: локальный индекс пакетов `data/skills/index.json` (envelope, fail closed) + импорт = diff rev/validate + sha256 в манифесте; injection отключён; без публикации v1.0 (ADR-07).
- Тесты: `tests/test_skills_format.py`, `test_skills_loader.py`, `test_skills_api.py`, `test_skills_index.py`, `test_skills_ui.py` (35 passed); ROADMAP_CONSOLIDATED §4.2 R-038..R-041 → DONE, §13 append LANE3-SKILL.

## v.3.19.15 Model — 28.11.2026 — hotfix(updater): шаг 2 «Резервирование и обновление» больше не зависает на больших untracked-файлах
## v.3.19.14 Model — 28.11.2026 — Phase A хвост (lane2), PR #97–#99

**Lane2 CI/OPS (PR #97, issue #94): R-028/R-029/R-030 → DONE**
- CI-02 (R-028): e2e/integration REST-тесты в CI — `tests/test_e2e_api.py` (FastAPI-app в fixtures без nicegui-импортов, TestClient/httpx; сценарии: `GET /api/updates/overview` read-only, mutating без Origin → 403 `origin_required`, `GET /api/agents/capabilities`, `GET /api/security/audit`) + новый job `Integration (pytest)` в `.github/workflows/ci.yml` на ubuntu-latest + windows-latest со slim-deps (fastapi/httpx/pytest/ollama).
- CI-03 (R-029): адаптивный test-gate — job `change-scope` (path-filter: PR только с `docs/**/*.md` → docs-gate `tests/test_docs_hygiene.py` + `tests/test_docs_api.py`, иначе полный `python -m pytest tests -v`); полный suite также в nightly (schedule cron) и по label `full-ci` на PR; guard-тесты политики — `tests/test_ci_gate.py`; политика gate описана в PR body; required status checks для merge = зелёный CI.
- OPS-01 (R-030): smoke реальной Windows/MEGA-машины — `scripts/smoke_windows.ps1` (ASCII-only, без BOM, пути с `$` в одинарных кавычках, git только через `& git $args`, dry-режим по умолчанию, `-Apply` для обновления в IDLE) + чек-лист `docs/OPERATIONS.md` (установка в `G:\Mega\git\drmAIcu`, launcher, апдейт в IDLE, обновление, restart); CI job `ops-smoke-parse` только парсит скрипт (`Parser::ParseFile` + ASCII/no-BOM check), без запуска.
- ROADMAP_CONSOLIDATED §3.6: R-028/R-029/R-030 → DONE; §13: append-строка LANE2-CI-OPS.

**Lane2 UX (PR #98, issue #95): R-004/R-008/R-022/R-023 → DONE**
- UPD-04 (R-004): Мастер обновления — видимые шаги прогресса (done/active/pending) с прогресс-баром (role=progressbar), русские подписи активного шага и операции, block-инструкции «Что делать» для каждой блокировки, чип «Доступно обновление» из read-only GET /api/updates/overview (новое read-only поле update_available в read-model core/updater/manager.py), диалог подтверждения ручного восстановления (ConfirmDialog вместо window.confirm). Файлы: src/components/tabs/UpdateWizardTab.tsx, src/components/tabs/updatePresentation.ts, src/components/updates/* (хук useUpdateWizard + Header/JournalPanel/ActionSections/Report/HistorySection).
- GIT-UX-01 (R-008): Sync UX — предупреждения об identity (detached HEAD / нет upstream, fail closed из R-007) в Обзоре и карточке репозитория, кнопка предпросмотра блокируется при warning; read-only поле detached в repo_status/sync_preview (plugins/repos/repos_service.py); русские подписи шагов Sync, чип «push подтверждён (upstream = HEAD)», aria-live на панели результата, NoticeBanner/StatusChip. Помощники: src/components/repos/syncPresentation.ts, src/components/repos/notice.ts.
- UI-01 (R-022): typed API-контракты Update Manager в src/types/index.ts (UpdateOverview/UpdateJournal/UpdateProgress/UpdateDiagnostics/…, RepoStatus.detached); декомпозиция UpdateWizardTab.tsx 35.6→4.7 КБ (хук + подкомпоненты в src/components/updates/); RepositoriesTab.tsx остаётся source-контрактом тестов (tests/test_repos_ui*.py) — вынесены только pure-хелперы.
- UI-02 (R-023): единый язык доступности — новые общие компоненты src/components/ui/: ConfirmDialog (role=alertdialog, Escape, возврат фокуса), NoticeBanner (role=status/alert + кнопка закрытия), ProgressBar (role=progressbar), StatusChip (статусы с тоном); точечные правки в своих табах: aria-pressed у tablist, focus-visible ring, aria-live/role=alert, responsive-сетки без изменений.
- Тесты: tests/update_presentation.test.mjs расширен (шаги/подписи/blockers/форматирование), новый tests/test_ui_presentation.test.mjs (syncPresentation); CI green: pytest 452 passed / 1 skipped, npm run typecheck, npm run build, npm run test:frontend.

**Lane2 AI/PLUG/OBS/DOC (PR #99, issue #96): R-017/R-019/R-020/R-024/R-031/R-032 → DONE**
- **PLUG-02 (R-017, AUDIT→DONE)**: диагностика плагинов — `PluginManager.self_check()/health_all()/manifest_versions()` в `core/plugins/manager.py` (data-директории, registry, api_version, entry_point, версионирование манифестов registry vs диск vs каталог → `update_available`), self-check при старте в `startup_plugins()` (событие `plugins.self_check` в core/obs), новый read-only `api/routes_plugins.py` (`GET /api/plugins/{diagnostics,health,manifests}`; регистрация — единственный include_router в main.py, ДО plugin_router, чтобы не перехватывал `/{pid}`), UI-секция «Диагностика» в PluginsTab.tsx; PLUGIN_API_CONTRACT §10 и PLUGIN_SYSTEM.md обновлены; тесты `tests/test_plugins_diagnostics.py`.
- **AI-02 (R-019, AUDIT→DONE)**: аудит протоколов провайдеров — `PROVIDER_PROTOCOL_META` + `AgentEngine.provider_protocols()` (kind/protocol/SSE/auth/limits/timeout, base_url с redaction, ключи только флагом configured) и `fallback_chain()` в `agent_engine.py`, TTFT/elapsed/tps записываются через `_record_run` в историю запусков + core/obs, read-only `GET /api/providers/protocols` в `api/routes_providers.py`, UI-панели «Протоколы провайдеров» (ProvidersTab) и «Метрики моделей TTFT» (ModelsTab); тесты `tests/test_ai02_protocols.py`.
- **AI-03 (R-020, AUDIT→DONE)**: council/judge/pipeline — расширение существующей логики без переписывания: `JUDGE_CRITERIA`, новое SSE-событие `judge_verdict` (winner_index/winner_name по «Вариант #N»), provenance в meta (кто/какая модель/prompt_sha256, агенты, судья, критерии; шаги pipeline + зависимости «step N+1 потребляет output шага N»), `step_done` + provider/model, `_record_run` для council/pipeline, read-only `GET /api/agents/runs` в `api/routes_agents.py`, UI-панель «Запуски агентов — provenance» в AgentsTab; тесты `tests/test_ai03_council.py`.
- **OBS-01 (R-024, AUDIT→DONE)**: новый модуль `core/obs.py` — структурированные события (ring buffer, retention max событий/возраст, correlation IDs + заголовок X-Correlation-ID, redaction через `api.shared.redact_text` SEC-02, secret-like поля маскируются в `***`), метрики (counters/gauges, история запусков LLM, ресурсы RAM/VRAM с принципом «unsupported ≠ 0» = null вместо 0.0); read-only `GET /api/obs/events` и `GET /api/obs/metrics` в `api/routes_system.py`; `docs/OBSERVABILITY.md`; тесты `tests/test_obs.py`.
- **DEP-01 (R-031, AUDIT→DONE)**: аудит зависимостей — все записи `requirements.txt` импортируются в runtime-коде; мёртвые пакеты удалены из `package.json` dependencies (@dnd-kit/*, @supabase/supabase-js, canvas-confetti, date-fns, framer-motion, lucide-react, react-router-dom, recharts, @types/canvas-confetti), `package-lock.json` пересобран (`npm install --package-lock-only`; `npm ci` воспроизводим), добавлен `requirements-dev.txt` (pytest), инструкции по установке в README (`pip install -r requirements.txt`, `npm ci`); поле `version` не тронуто (релизный bump у владельца релиза); тесты `tests/test_deps_audit.py`.
- **DOC-01 (R-032, OPEN→DONE)**: `docs/HANDOFF.md` актуализирован (v3.19.13 + lane2 draft PR); `tests/test_docs_hygiene.py` расширен: все `docs/*.md` + README в hard-wrap guard, метаданные (H1, окончание файла переводом строки), структура ROADMAP_CONSOLIDATED (§3.3–3.6, §13, DONE-статусы lane2), покрытие `docs/OBSERVABILITY.md` и PLUG-02 эндпоинтов в PLUGIN_API_CONTRACT; новый `docs/OBSERVABILITY.md`; без паддинга больших файлов. ROADMAP_CONSOLIDATED: R-017/R-019/R-020/R-024/R-031/R-032 → DONE + запись LANE2 в §13.

## v.3.19.13 Model — 28.11.2026 — Phase A lanes, PR #85–#93
## v.3.19.12 Model — 28.11.2026

- Откат UPD-06 («намеренные локальные удаления», PR #76–#78): удалены реестр, API `/api/updates/intentional-deletions` и UI-кнопки — skip-worktree ломал стандартный git/Sync (удаления не попадали в `git add -A` и оставались в репо на GitHub).
- Сохранён и усилен restore-fallback: при конфликте с входящими изменениями локальные изменения восстанавливаются checkout'ом из backup stash (staged — через `reset <stash^2>`, untracked — из `stash^3`), конфликтующие пути — в `journal.restore_conflicts`.
- История обновлений: если HEAD продвинут вручную вне мастера, `history()` добавляет manual-запись (`manual: true`) с актуальной версией — блок «Последнее успешное обновление» больше не показывает устаревшую версию. Тест: `tests/test_update_history_manual.py`.

## v.3.19.11 Model (Текущая) — 28.11.2026

- Update Manager (UPD-06, упрощение): убран постоянный `skip-worktree` — Git и Sync снова видят намеренные удаления обычным образом (`git add -A`/Sync пушат их на GitHub, как раньше). Реестр `data/updater/intentional_deletions.json` теперь только для отображения: `check()`/`state()` не считают такие файлы «сохраняемыми изменениями», `apply()` исключает их из backup stash через `:(exclude)` pathspec и не восстанавливает после fast-forward; `skip-worktree` ставится временно только на время merge для файлов, конфликтующих с входящим обновлением, и снимается сразу после. `check()` вычищает из реестра пути, уже удалённые и запушенные; unmark («вернуть файл») восстанавливает файл из HEAD. Тесты: +3 (git add видит удаление после отметки, prune после коммита, конфликт удаления с входящим обновлением).

## v.3.19.10 Model (Текущая) — 28.11.2026

- Update Manager (UPD-06 fix): staged-удаления (`D ` в index, например после `git rm`) теперь попадают в `deleted_files` и доступны для отметки «намеренное удаление»; mark/apply возвращают запись файла в index из HEAD через path-reset перед `skip-worktree` (worktree не трогается). Также в поставку включён restore-fallback из ветки PR #76 (коммит 495027a). Тест: `test_staged_deletion_is_detected_and_markable`.

## v.3.19.9 Model (Текущая) — 28.11.2026

- Update Manager (UPD-06): намеренные локальные удаления отделены от сохраняемых изменений — локальный реестр `data/updater/intentional_deletions.json` + `git update-index --skip-worktree`; `check()` возвращает `deleted_files`/`intentional_deletions` и не включает такие файлы в `local_changes`/`local_files`; `apply()` не кладёт их в backup stash и не восстанавливает после fast-forward; unmark восстанавливает файл из индекса. API: GET/POST/DELETE `/api/updates/intentional-deletions`; UI: кнопки «намеренное удаление»/«вернуть файл» в мастере обновления. Тесты: `tests/test_update_intentional_deletions.py` (7 passed).

- Update Manager: восстановление локальных изменений после fast-forward при конфликте с входящими больше не обрывается с «Index was not unstashed»: fallback на прямой checkout из backup stash (staged — через `reset <stash^2> -- path`, untracked — из `stash^3`, удаления — из worktree), конфликтующие пути записываются в `journal.restore_conflicts` и показываются в UI; локальные версии не теряются (backup ref + bundle). Тесты: `tests/test_update_restore_conflicts.py` (4 passed).

## v.3.19.8 Model (Текущая) — 27.11.2026

- Update Manager: независимый read-only снимок запущенной версии, Git HEAD и локального origin/main, доступный без журнала обновлений; повторное чтение и явная диагностика вместо пустых полей.

## v.3.19.7 Model — 27.11.2026

- Статусы операций: серверный снимок этапов PATCHMASTER, индикаторы патчей и обновлений в шапке, сообщения текущего сеанса и честный итог пакетного применения, защита от повторного клика. JSON-патч 175 для исходной базы.

## v.3.19.6 Model — 27.11.2026

- Update Manager: живой структурированный журнал этапов и результатов команд, опрос во время входящей синхронизации и перезапуска; CI: frontend regression tests и отмена устаревших запусков. JSON-патч сопровождает реальные изменения PR.

## v.3.19.5 Model — 27.11.2026

- PATCHMASTER: JSON-патчи с расширениями JSON/TXT, проверка источника, архивирование без перезаписи старого архива, честный статус архивации, отчёты из манифеста после рестарта и блокировка повторного применения в интерфейсе.

## v.3.19.4 Model — 27.11.2026

- Update Manager: явная входящая синхронизация одним нажатием на зелёную иконку, последовательность check/apply/prepare и запрос перезапуска при необходимости, остановка при блокировках. Sync: прокрутка и подсветка действия после preview. ROADMAP и HANDOFF в каталоге MD.

## v.3.19.3 Model — 27.11.2026

- Update Manager: очистка ANSI при отображении stdout/stderr, реальные переносы строк, отдельная индикация успешного npm с предупреждениями и русские подписи состояний. Исходный журнал и логика обновления не изменены.

## v.3.19.2 Model — 27.11.2026

- Update Manager: постоянный отчёт завершения, архив событий и кодов, время и версии, раскрываемая история и копирование диагностики без необработанных логов.

## v.3.19.1 Model — 27.11.2026

- Update Manager: подтверждённый перезапуск из мастера, корректные этапы, блокировка check, тихий loopback-сервер и история завершения.

## v.3.19.0 Model — 27.11.2026

- Update Manager: актуальная версия без ложной блокировки, версии, живой индикатор этапа, история без вывода команд, LF в Git/CRLF checkout, supervisor собственных процессов.

## v.3.18.1 Model — 27.11.2026

- Update Manager: статический frontend вместо Vite dev в launcher, retry EPERM/EBUSY, повтор окружения без восстановления Git.

## v.3.18.0 Model — 27.11.2026

- Update Manager: межпроцессная блокировка, ограниченный retry записи журнала, fail-closed валидация, восстановление stash и проверка версии/HEAD после рестарта. Регрессионные тесты Windows/POSIX; результаты CI проверяются для конкретного коммита.

## v.3.17.0 Model — 27.11.2026

### Консолидация: security-hardening из #54 + UI-клинап Обзора из #59 + починка CI

- PATCHMASTER: fail-closed TS/JS-валидатор (PASS только при успешном Node-validator; UNAVAILABLE не маскируется), recovery barrier для незавершённого crash-журнала, возобновление прерванного rollback, проверка целостности backup при recovery apply, pending journal как recovery lock.
- Repos Sync: advisory-блокировка межпоток/межпроцесс, сверка staged tree до commit и tree созданного commit до push, redaction Git credentials из stdout/stderr, lock registry на WeakValueDictionary.
- Plugin Runtime: browser-origin guard для mutating /api/plugins/* (cross-site Origin и не-loopback Host отклоняются), PluginResourceGovernor (макс. 8 worker-процессов, 16 RPC), lifecycle worker-процессов с завершением process group (POSIX) / taskkill /T (Windows); STORAGE_CONTRACT.md.
- UI Обзора (решение заказчика): убраны блоки «Отдельные операции» и «Просмотр файла» — дублировали Sync и PATCHMASTER; backend-capabilities сохранены.
- Починены тесты после REST-рефакторинга api/ (3.14.0): main.* → engine./guards./api-роутеры; тесты LOG//api/logs → api/routes_system; repos.sync-тесты получают snapshot через repos.sync_preview. До фикса CI падал и на main (97 errors, 42 failed).
- Fix: refresh_hints вычислялись, но не возвращались из repo_sync — панель «✅ Актуально» всегда была пустой.
- Версия 3.16.1 → 3.17.0 (version.py + package.json + package-lock); README/ARCHITECTURE/USER_GUIDE/HANDOFF/NEW_FEATURES актуализированы. Итог: 335 passed, 1 skipped.

## v.3.16.1 Model (Текущая) — 26.11.2026

### Обзор репозитория: убраны мёртвые блоки UI

- Удалён блок «🛠 Отдельные операции (каждая с подтверждением WRITE)»: fetch/pull/push дублируют Sync и провоцируют обход одного пайплайна — Sync остаётся единственной точкой получения/отправки (решение заказчика).
- Удалён блок «📄 Просмотр файла»: чтение файлов доступно через PATCHMASTER и вкладку Изменения; дублирование в Обзоре тратило место.
- Backend не тронут: capabilities repos.read_file/repos.fetch/repos.pull/repos.push остались зарегистрированными (используются тестами и rebase-баннером).

## v.3.16.0 Model — 26.11.2026

### Sync одной кнопкой: без подтверждения WRITE (решение заказчика)

- Кнопка «Синхронизировать» выполняет add -A → commit → pull --rebase → push сразу, без плашки «Требуется подтверждение WRITE» — как sync.bat, одним нажатием (решение заказчика от 26.11.2026).
- Ядро: явный allowlist AUTO_CONFIRMED_CAPABILITIES в core/plugins/api.py — исключение только для (repos, repos.sync); остальные WRITE-операции (add/commit/push/pull/fetch/checkout/rebase) по-прежнему с подтверждением, разрешение repos.sync по-прежнему выдаётся/отзывается в Плагинах → Разрешения.
- Preview diff остался: «Предпросмотр Sync» по-прежнему показывает полный diff; при обрезанном diff — чекбокс осознанного продолжения.
- UI: тексты кнопок («Синхронизировать (add -A → commit → pull --rebase → push, без подтверждения)») и подсказок приведены к новой механике; plugin.json 1.2.1 → 1.3.0.
- Тесты: test_sync_no_confirmation.py (новый: repos.sync — auto, allowlist не ослабляет остальные WRITE), обновлены test_repos_plugin/test_repos_last_sync/test_sync_refresh_hints/test_repos_ui_changes/test_repos_ui4_fixes.

## v.3.15.0 Model — 26.11.2026

### Sync: честные подсказки после обновления (закрытие разрыва с sync.bat)

- repos.sync возвращает `pulled_files` (файлы полученных с remote коммитов) и `refresh_hints` — панель «✅ Актуально» подсказывает требуемые шаги: `npm install` при изменении package.json/package-lock.json (шаг 2.7 sync.bat, которого не было в плагине), `npm run build`/перезапуск при изменениях src/, перезапуск панели при .py-файлах.
- Команды плагин не запускает (замороженная политика: WRITE только через гейтвей с подтверждением) — только честные подсказки в результате Sync.
- UI: RepositoriesTab рендерит подсказки в панели результата Sync; тесты: tests/test_sync_refresh_hints.py (4 шт).

## v.3.14.0 Model — 26.11.2026

### Декомпозиция REST-слоя main.py в api/

- main.py (67 КБ, ~40 эндпоинтов) разрезан на пакет api/ по образцу core/plugins/routes.py: routes_system (статус/версия/логи/ресурсы/md/рестарт), routes_agents (task/agents/pipelines/context), routes_providers (модели/ping/config), routes_patches (обёртка PATCHMASTER), routes_project (скан/очистка/архив/история); общие зависимости — api/shared.py (пути, settings.json, LOG/log(), load_cfg(), реестр движка get_engine/rebuild_engine).
- main.py — точка сборки: CORS, монтаж plugin_router + 5 доменных роутеров, create_ui(), __main__ с recover_journal; поведение эндпоинтов перенесено 1:1, TestClient(main.app) в тестах работает как раньше.
- /api/patches/verify-108: проверка endpoint_uses_unified теперь сканирует и api/routes_patches.py (после переноса строка уехала из main.py).
- Исправлен неработавший паттерн classify_file для одноразовых скриптов: r'^(apply|fix|...)_.*\\.py$' (двойной бэкслеш в raw-строке, regex не совпадал никогда) → r'^(apply|fix|...)_.*\.py$'.
- Версия 3.13.1 → 3.14.0 (version.py + package.json); README/ARCHITECTURE/HANDOFF/USER_GUIDE актуализированы, цифры тестов приведены к фактическим (300 passed, 1 skipped).


## v.3.13.1 Model — 26.11.2026

### Resilience: разноверсионные файлы плагина после прервавшейся синхронизации

- Симптом у пользователя: в логах поток `repos: capability_failed; module ... has no attribute ...` — git pull оборвался, когда облако удерживало файл, и оставил plugin.py новым, а repos_service.py старым; плагин стартовал «наполовину».
- Fix: самопроверка при initialize() — плагин проверяет наличие всех функций repos_service и при несовпадении версий не запускается, показывая одну понятную ошибку со списком отсутствующих функций и путём исправления (пауза облака → git pull → удалить __pycache__ → перезапуск).
- Плагин Репозитории v1.2.1; тест `test_initialize_fails_fast_on_mixed_versions`.
- Добавлен docs/HANDOFF.md — точка входа нового исполнителя: замороженные правила, чек-лист версионирования, роадмап, грабли (облачные блокировки, CRLF, частичный pull).

## v.3.13.0 Model — 26.11.2026

### Sync: честное уведомление «Актуально: локальная копия = GitHub»

- Проблема: после успешного Sync без локальных изменений UI писал загадочное «Синхронизация выполнена без нового коммита» — было непонятно, что произошло и актуальна ли копия.
- Бэкенд (`repos_service.repo_sync`): фиксируется HEAD до и после `pull --rebase`; если HEAD сдвинулся — в результат включаются `pulled_count` и список `pulled` (sha + тема, до 20) реально полученных с remote коммитов.
- Фронтенд (вкладка Репозитории): панель успеха заменена крупным зелёным блоком «✅ Актуально: локальная копия = GitHub» с веткой и HEAD, строкой «↑ Отправлено: commit …» либо «локальных изменений не было», и блоком «↓ Получено с remote: N коммит(ов)» со списком; если ничего не пришло — явное «новых коммитов с remote не пришло».
- Лог: сообщение после Sync теперь тоже честное (актуально, отправлено/не было изменений, получено с remote, HEAD).
- Техдолг: шапки документации актуализированы (#10–#50); проверены фоновые опросы — anti-jitter (обновление только при реальном изменении данных) уже покрыл Footer/Патчи/Плагины, мёртвый код тестов GitHub-плагина удалён в консолидации.
- Тесты: `test_sync_result_reports_pulled_commits` (реальный remote: 2 коммита competitor'а → pulled_count=2, повторный sync → 0), контракт `test_sync_success_panel_shows_uptodate_and_pulled`, обновлён `test_sync_result_panel_has_always_visible_header`.
- Устойчивость к облачным папкам (реальный кейс: проект в G:\Mega\, клиент Mega удержал registry.json — плагин упал в error): окно retry atomicio увеличено 10×0.5с → 20×1с (~16 с); сбой записи registry.json больше НЕ роняет плагин — состояние живёт в памяти (persist_error), деградация честно видна в /api/plugins (data_warnings), health() и янтарным баннером во вкладке «Плагины».
- tests/test_persist_degrade.py (6 тестов): retry переживает кратковременную блокировку, честная ошибка при исчерпании, registry переживает заблокированный файл, manager/routes/UI показывают деградацию.
- Итого 299 passed, 1 skipped.

## v.3.12.9 Model (Текущая) — 26.11.2026

### Версия в оболочке из единого источника (исправление застарелого хардкода)

- Исправлено: шапка UI показывала захардкоженную `v.3.6.1 Model` с первых релизов и не менялась ни в одном PR — пользователь не мог понять, применился ли патч.
- Новый endpoint `GET /api/version` (main.py) — возвращает версию из `version.py` (единый источник B68), без обращений к внешним сервисам.
- Фронтенд: `loadAppVersionApi()` (services/api.ts), загрузка при монтировании App.tsx, Header.tsx показывает `v.{version} Model` из пропа — хардкод удалён.
- Убран фейковый хардкод `v.3.6.1` из стартового лога в constants.ts.
- Контрактный тест `test_B68_shell_version_from_api`: хардкод версии в Header.tsx запрещён, цепочка Header ← App ← /api/version ← version.py зафиксирована.
- Диапазон PR в шапках документации актуализирован: #10–#49.
- Итого 291 passed, 1 skipped.

## v.3.12.8 Model (Текущая) — 26.11.2026

### Этап 5: интеграция PATCHMASTER ↔ Sync (мост только для чтения)

- PATCHMASTER остаётся обязательным шлюзом AI-изменений исходников; Repos Plugin файлы НЕ пишет и `apply_patch` не вызывает (закреплено contract-тестом).
- Новая capability `repos.patch_status` (READ, auto): читает `patch_manifest.json` и `patch_journal.json` движка — последние применённые патчи (patch_id, файлы, время), незавершённая транзакция (crash-журнал op=apply), блокировка движка (повреждённый manifest, B52).
- Перекрёстный анализ: файлы применённых патчей, ещё не закоммиченные в drmAIcu (`unsynced_files`) — вычисляется пересечением с git status, только для корня проекта.
- UI «Репозитории»: янтарный баннер «🩹 PATCHMASTER: патчи применены, но ещё не закоммичены (N)» со списком файлов и путём исправления (Предпросмотр Sync → сообщение коммита → Синхронизировать); красные баннеры при crash-журнале (перезапуск → recover_journal) и при заблокированном движке (восстановление patch_manifest.json из .corrupt-копии).
- Баннер обновляется при открытии вкладки и после каждого Sync.
- Тесты: +7 (регистрация READ/auto, unsynced-файлы, закоммиченный патч не репортится, crash-журнал → in_progress, повреждённый manifest → engine_blocked, read-only contract, UI contract). Итого 290 passed, 1 skipped.

## v.3.12.7 Model (Текущая) — 26.11.2026

### Репозитории: preview Sync показывает входящие коммиты с remote

- Проблема: при отсутствии локальных изменений preview показывал «0 файлов, изменённых нет», хотя Sync (как sync.bat) тянул с remote новые коммиты — пользователь не видел, что именно произойдёт.
- Preview Sync теперь сначала выполняет `git fetch --all --prune` (обновляет только remote-tracking refs, рабочее дерево не меняется; при сбое сети — честная пометка «fetch не удался» с путём исправления, preview продолжается).
- Точный ahead/behind по upstream (`rev-list --left-right --count`; `rev-list` добавлен в allowlist git_service — read-only) и список входящих коммитов (`HEAD..upstream`, первые 20: sha + тема).
- UI: в заголовке preview — счётчики «↑N на отправку · ↓M с remote»; если локальных изменений нет, но есть входящие — «Локальных изменённых файлов нет, но Sync получит с remote N коммит(ов)» + список «Придёт с remote».
- `rev-list` добавлен в allowlist git_service (read-only команда).
- Тесты: +1 (preview видит 2 входящих коммита при чистом рабочем дереве, fetch_ok=true, snapshot стабилен) +1 UI contract. Итого 283 passed, 1 skipped.

## v.3.12.6 Model (Текущая) — 26.11.2026

### Репозитории: персистентный результат Sync (state плагина, §9.1)

- Проблема: панель результата Sync стиралась периодическим обновлением страницы.
- `ctx.save_state()`/`ctx.load_state()` — новое API плагинов: произвольное персистентное состояние в `data/plugins/state/<id>/state.json` (§9.1, атомарная запись).
- Новая capability `repos.last_sync` (READ, auto): возвращает последний результат Sync для репозитория — и при успехе, и при ошибке (rebase-конфликт, отказ push и т.д.) с меткой времени попытки.
- `repos.sync` теперь записывает каждый результат в state плагина (последние 20 репозиториев) — сбой хранения не отменяет выполненный Sync.
- UI: панель результата восстанавливается при монтировании вкладки (переживает обновление страницы и перезапуск панели), под заголовком показывается «последняя попытка: ДД.ММ.ГГГГ · ЧЧ:ММ (UTC+3)».
- Тесты: +5 (state roundtrip, регистрация capability, персистентность между перезапусками менеджера, неудачный Sync с rebase-конфликтом записывается, неизвестный репозиторий → found=false), +1 UI contract. Итого 281 passed, 1 skipped.

## v.3.12.5 Model (Текущая) — 26.11.2026

### Репозитории #4: консолидация PR #41 + UX-финал (результат Sync всегда виден, модалка деталей коммита)
- Консолидация последнего открытого PR #41 (fix/repos-plugin-security-sync) в main: ветка конфликтовала с #42–#44, уникальные части портированы — восстановление после прерванного rebase и жёсткая валидация регистрации capabilities. Security-работа #41, уже вошедшая в main через #42–#44 (минимальная политика gateway, привязка подтверждений к контексту, symlink/branch/remote-redaction/worktree, snapshot-binding), не дублировалась; expected_files-binding #41 не портирован — полностью покрывается snapshot-хешем main.
- Восстановление после rebase-конфликта: capabilities `repos.rebase_state` (READ/AUTO — активен ли rebase и список конфликтных файлов), `repos.rebase_continue` / `repos.rebase_abort` (WRITE/CONFIRM). При активном rebase в «Обзоре» — янтарный баннер со списком конфликтов и подсказкой «Разрешите конфликты в файлах, нажмите «git add -A», затем «rebase --continue»». `rebase --continue` с неразрешёнными конфликтами отклоняется с «Путём исправления».
- Allowlist git_service: добавлена мутирующая команда `rebase` (выполняется под межпроцессной блокировкой репозитория); разрешён единственный глобальный префикс `git -c core.editor=: rebase --continue` (без внешнего редактора), остальные `-c`-префиксы отклоняются.
- Валидация register_capability: отклоняются дубликат имени capability и permission, не объявленный в манифесте плагина; эффективная политика подтверждения вычисляется на момент вызова (максимум объявленной и минимальной по уровню разрешения); передача confirmation_token в AUTO-capability отклоняется (`unexpected_confirmation`).
- UX: результат Sync всегда виден — постоянный заголовок над пошаговым журналом: «✅ Синхронизация выполнена: создан commit и выполнен push» / «✅ Синхронизация выполнена без нового коммита (pull --rebase → push)» / «❌ Синхронизация не завершена — см. упавший шаг ниже», плюс HEAD созданного коммита. Успех больше не исчезает незаметно.
- UX: детали коммита в «Истории» — современное модальное окно вместо нативного `title`-tooltip: клик по строке открывает окно (Escape/✕/клик по фону закрывают) с темой, sha, датой и временем HH:MM (UTC+3), полным телом коммита и блоком «Этот коммит вошёл в ветку через мердж».
- UX: при отсутствии изменений в предпросмотре Sync кнопка «Перейти к подтверждению WRITE» не показывается — вместо неё «Продолжить без коммита (pull --rebase → push, потребуется подтверждение)».
- Новые тесты: tests/test_repos_ui4_fixes.py (6 контрактов UX и rebase-recovery); test_rebase_recovery_reports_conflicts_and_requires_explicit_actions на реальном git (конфликт → state → continue/abort, gpgsign off для песочницы); валидация register_capability в test_repos_security_hardening.py; контракт истории в test_repos_ui3_fixes.py обновлён под модалку вместо tooltip.
- Тесты: python -m pytest tests -q → 275 passed, 1 skipped; npx tsc --noEmit и npm run build — чисто. Версия 3.12.4 → 3.12.5.

## v.3.12.4 Model (Текущая) — 26.11.2026

### Репозитории #3: диалог перед sync, полный текст коммита, чистые логи (по итогам тестирования PR #39)
- Перед синхронизацией при наличии незакоммиченных файлов — обязательный предпросмотр: полный diff, список файлов, stat; затем явное подтверждение WRITE. Пустое сообщение коммита блокирует продолжение (оно обязательно, как в sync.bat). Слито с флоум Sync diff preview из #44; остаточная модалка syncConfirm (причина TS2304 в CI) удалена.
- При неудачной синхронизации выше пошагового журнала — отдельный красный блок с текстом ошибки и «Путём исправления: …» (переносы строк сохранены, не одна простыня).
- Вкладка «История»: полный текст коммита в всплывающей подсказке при наведении (git log теперь отдаёт и body коммита — RS/US-разбор многострочных сообщений); мерж-коммиты больше не рисуются отдельными строками — «вошёл через мерж» видно в той же подсказке; автор и метка UTC+3 из строки убраны (время HH:MM Europe/Moscow осталось).
- Текущий репозиторий с путём — под заголовком «📁 Репозитории»; отдельная строка-плашка сверху удалена, путь живёт в одном месте — ⚙ Настройки.
- Логи без ложных ошибок: «confirmation_required» — это не ошибка, а штатное ожидание подтверждения WRITE (смена уровня warn → info в Capability Gateway), в фильтр «Ошибки» больше не попадает.
- Новые тесты tests/test_repos_ui3_fixes.py (10): body коммита через repo_log на реальном git, мерж для lineage, UI-контракты preview-флоуа/блока ошибки/подсказки; 1 контракт обновлён в test_repos_ui2_fixes.py (метка UTC+3 убрана по запросу).
- Тесты: python -m pytest tests -q → 239 passed. Версия 3.12.3 → 3.12.4.
## v.3.12.3 Model (Текущая) — 26.11.2026

### Синхронизация: честный доступ + UX-полировка (по итогам тестирования PR #38)
- Честная причина «проблемы с доступами» при sync с изменениями найдена: это не git, а [WinError 5] при os.replace данных панели (confirmations.json.tmp → confirmations.json) — файл мгновенно захватывает антивирус/индексатор/облачная синхронизация (G:\Mega\).
- Новый core/plugins/atomicio.py: атомарная запись с 10 повторными попытками (0,05→0,5 c) — кратковременные блокировки Windows проходят незаметно; неудача отдаёт ошибку с полным путём исправления. Все 5 менеджеров состояния (confirmations/permissions/registry/secrets/settings) переведены на него.
- Вкладка «Логи»: кнопка «✕ Очистить ошибки (N)» — удаляет записи error/warn из ядра (DELETE /api/logs/issues) и из журналов активности плагинов (ActivityJournal.clear_issues); info/действия остаются.
- Вкладка «История»: рядом с датой — время HH:MM UTC+3 (ISO-дата из git %aI честно конвертируется в Europe/Moscow).
- Вкладка «Репозитории»: путь к репозиторию перенесён в модальное окно «⚙ Настройки» (кнопка после «Изменения»), правая часть path bar с веткой/↑↓/счётчиками убрана (ветка и ahead/behind — в карточке «Текущий проект», счётчик изменений — прямо на кнопке «Изменения (N)»).
- Вкладка «MD»: карточки и кнопки ниже по высоте, шрифт содержимого на пункт меньше (15 px вместо 16), перед «Просмотр/Редактор» — селектор размера шрифта (13–18 px, выбор сохраняется).
- docs/USER_GUIDE: разбор [WinError 5] с путями исправления + кейс кнопки «Очистить ошибки».
- Новые тесты: tests/test_repos_ui2_fixes.py (12: retry при временной блокировке, fix-path при постоянной, все менеджеры на atomicio, clean_issues журнала, эндпоинт очистки LOG, UI-контракты модального окна/счётчика/UTC+3/селектора шрифта), 1 контракт обновлён.
- Тесты: python -m pytest tests -q → 229 passed. Версия 3.12.2 → 3.12.3.
## v.3.12.2 Model (Текущая) — 26.11.2026

### Вкладка «Репозитории»: контекст текущего проекта и статусы файлов
- Кнопка «Изменения» подсвечивается оранжевым, если есть незакоммиченные изменения открытого репозитория.
- Новая карточка «Текущий проект» в разделах Ветки и Изменения: путь репозитория, ветка, upstream, сколько не запушено/не получено, URL удалённых репозиториев (git remote -v); при пустом remote — предупреждение с командой git remote add origin <URL>.
- Раздел «Изменения»: список файлов именно открытого репозитория со статусами (изменён/новый/удалён, staged/unstaged) + кнопка «Обновить».
- Ошибки commit/синхронизации/push дополнены путями исправления («Путь исправления: …») — в плашке и во вкладке Логи.
- docs/USER_GUIDE: новые кейсы («требуется сообщение коммита», «файлы вложенного проекта в Изменениях»).
- Новые тесты `tests/test_repos_ui_changes.py` (6): fix-path в ошибках commit/sync/push (push — на реальном отклонённом push), UI-контракт вкладки.
- Тесты: python -m pytest tests -q → 217 passed. Версия 3.12.1 → 3.12.2.

## v.3.12.1 Model (Текущая) — 26.11.2026

### MD-разметка «как положено» (как на GitHub)
- Вкладка MD, режим Просмотр: явная иерархия заголовков как на GitHub — h1 крупный жирный, h2 поменьше жирный, оба с нижним подчёркиванием (border-b), h3–h6 убывают по размеру; стили заданы через components (`mdComponents` в MDTab.tsx) и не зависят от особенностей typography-плагина.
- Убраны жёсткие переносы строк внутри абзацев во всех md-файлах (README, ARCHITECTURE, USER_GUIDE, PLUGIN_SYSTEM, PLUGIN_API_CONTRACT, NEW_FEATURES): из-за remark-breaks они превращались в разрывы строк посреди предложения. Теперь каждый абзац — одна строка, абзацы разделены пустыми строками.
- Исправлены потерянные пробелы в docs/PLUGIN_SYSTEM.md и docs/PLUGIN_API_CONTRACT.md («Plugin SystemdrmAIcu» → «Plugin System drmAIcu», «Реестрpersistируется» → «Реестр persistируется», «APIdrmAIcu» → «API drmAIcu»).
- Новый тест-гигиена `tests/test_docs_hygiene.py` (9 тестов): запрещают жёсткие переносы внутри абзацев вне код-блоков во всех md-файлах, охраняют CRLF в CHANGELOG и явные заголовки в MDTab.
- Актуализированы шапки USER_GUIDE (версия 3.12.1, счётчик тестов).
- Тесты: python -m pytest tests -q → 211 passed. Версия 3.12.0 → 3.12.1.
## v.3.12.0 Model (Текущая) — 26.11.2026

### Ошибки видно нормально: липкие плашки + полное логирование во вкладке «Логи»
- Причина бага «ошибка мигает и исчезает»: после синхронизации тихая перезагрузка статуса (openRepo) мгновенно затирала только что показанную ошибку своим «репозиторий открыт»; теперь перезагрузка статуса идёт в silent-режиме и плашку не трогает — ошибка видна, пока пользователь сам её не закроет (клик по плашке)
- Ошибки синхронизации/git дополучают путь исправления (safe.directory, права доступа, авторизация GitHub, non-fast-forward, конфликт слияния, index.lock, detached HEAD) — синхронно с разделом «Типовые ошибки и пути исправления» в USER_GUIDE
- Вкладка «Логи» теперь получает ВСЕ ошибки: раньше /api/logs отдавал только лог ядра (main.py LOG), а ошибки плагинов и ошибки UI туда не попадали
- Бэкенд: GET /api/logs объединяет лог ядра с ошибками/предупреждениями плагинов (новый PluginManager.recent_issues — чтение data/plugins/activity/*.jsonl); новый POST /api/logs — принимает ошибки UI и сохраняет их в общий LOG (переживают перезагрузку страницы)
- Фронтенд: addLog (useLogs) отправляет запись на бэкенд (POST /api/logs, fire-and-forget) и дедуплицирует по time+message; вкладки «Репозитории» и «Плагины» пишут каждую ошибку в лог
- Вкладка «Логи»: фильтры «Все (N)» / «Ошибки и предупреждения (N)», пустые состояния; подпись обновления исправлена на реальные 10 сек
## v.3.11.2 Model (Текущая) — 26.11.2026

### Права плагинов сохраняются сразу + переносы строк в MD
- Разрешения (вкладка «Плагины» → «Разрешения»): клик по бейджу «выдано/нет» теперь мгновенно сохраняет разрешение на бэкенде (PUT /api/plugins/{id}/permissions); ранее менялся только локальный draft, и после обновления страницы всё сбрасывалось, если не нажать кнопку «Сохранить разрешения» (кнопка удалена за ненадобностью)
- MD-просмотр: подключен remark-breaks 4.0 — одиночный перевод строки рендерится как перенос (<br>), как в GitHub-комментариях; строки без пустой строки между абзацами больше не склеиваются в «простыню»

## v.3.11.1 Model (Текущая) — 26.11.2026

### Автосинхронизация npm-зависимостей (инцидент после PR #33)
- Причина инцидента: PR 3.11.0 добавил npm-зависимость react-markdown; node_modules не хранится в git, а sync.bat зависимостей не ставил — после pull фронтенд падал в оверлей Vite «Failed to resolve import "react-markdown"»
- sync.bat: запоминает HEAD до pull, после pull сравнивает package-lock.json и при изменении автоматически выполняет npm install; при сбое выводит пути исправления (проверка node/npm, восстановление через удаление node_modules + package-lock.json, ссылка на docs/USER_GUIDE.md)
- launcher.bat: npm install теперь выполняется при каждом старте (сверка с package-lock.json), а не только при самом первом запуске; добавлен setlocal enabledelayedexpansion для корректной обработки ошибок
- docs/USER_GUIDE.md: в «Типовые ошибки и пути исправления» добавлен кейс «Белый экран / оверлей Vite Failed to resolve import после обновления»

## v.3.11.0 Model (Текущая) — 26.11.2026

### Рендер Markdown и UX документации
- MD-файлы во вкладке «MD» снова отображаются как разметка, а не сырое полотно: подключен `react-markdown` (10.1.0) + `@tailwindcss/typography`; режимы «👁 Просмотр» / «✏️ Редактор», по умолчанию открывается Просмотр, при выборе другого файла — тоже Просмотр (правки не теряются, «Сохранить» работает в обоих режимах)
- Кнопки файлов во вкладке «MD» без ведущего пути: `docs/ARCHITECTURE.md` → «ARCHITECTURE.md», файл в корне → «/README.md»
- Из вкладки «Плагины» по решению пользователя удалена кнопка «📖 Описание системы плагинов» (документация теперь во вкладке «MD»)

### Понятные ошибки
- Ошибка `permission not granted` при Синхронизации/commit/push в интерфейсе больше не сырая: фронт превращает её в сообщение с указанием нужного WRITE-разрешения (`repos.sync`/`repos.write`) и пути исправления (Плагины → Разрешения → repos), код `permission_denied`
- `docs/USER_GUIDE.md`: новый раздел «Типовые ошибки и пути исправления» — permission not granted (WRITE-разрешения выдаются только вручную), git `safe.directory`/«dubious ownership» с командой `git config --global --add safe.directory <путь>`, «not a git repository», «Access is denied» (права на папку, антивирус/Mega-синхронизация, заблокированные файлы), backend не доступен

## v.3.10.0 Model (Текущая) — 26.11.2026

### UX-исправления и документация в docs/
- Липкие ошибки в вкладке «Репозитории»: ошибка при открытии пути больше не пропадает — хранится в sessionStorage и переживает перерисовку/перезагрузку страницы, снимается кликом или новым действием
- Анти-джиттер: удалён секундный таймер часов в App.tsx (состояние нигде не использовалось, но перерисовывало всё дерево каждую секунду)
- Анти-джиттер: интервалы опроса увеличены (PLUGINS 15 с, OLLAMA 15 с, LOGS 10 с, MODELS 30 с, PATCHES 15 с, ресурсы 10 с) + проверка изменений перед setState в usePlugins/useOllama/usePatches/Footer — элементы страницы и счётчики памяти больше не «дёргаются» без реальных изменений
- Собрана документация: ARCHITECTURE/USER_GUIDE/NEW_FEATURES/CHANGELOG переехали в `docs/`, в корне — только README.md; список документов во вкладке «Документация» обновлён (включая PLUGIN_SYSTEM и PLUGIN_API_CONTRACT)
- Новая кнопка «📖 Описание системы плагинов» во вкладке «Плагины» — показывает `docs/PLUGIN_SYSTEM.md` через разрешённый маршрут `GET /api/md/docs/...`
- `loadMDFile`/`saveMDFile` документации: поддержка вложенных путей `docs/*.md` (посегментное кодирование URL)
- ИСПРАВЛЕНО периодические перезагрузки страницы на всех вкладках: Vite-dev следил за всем проектом без игноров — любое записываемое бэкендом служебное состояние (data/plugins/*, журнал плагинов пишется при каждом exec capability, settings.json/agents.json/pipelines.json, patch/, backups/) вызывало ПОЛНУЮ перезагрузку страницы; в vite.config.js добавлен server.watch.ignored для всех рантайм-файлов
- Честная ошибка открытия репозитория: если git status вернул сбой (ok=false), отображается реальное сообщение ошибки git вместо заготовки «неожиданный ответ gateway»; отдельный текст для случая, когда READ-статус внезапно запросил подтверждение

## v.3.9.0 Model (Текущая) — 26.11.2026

### Repositories Plugin v1.0 — замена sync.bat + GitHub Desktop
- GitHub App удалён целиком: плагин `github` (`plugins/github/`, клиент JWT/Installation Token, вкладка «GitHub») полностью вырезан; `pyjwt` убран из зависимостей. Авторизация push/pull — как в локальном git (Credential Manager/SSH), плагин ничего не хранит.
- Новый плагин `repos` (`plugins/repos/`): READ-авто (`repos.status`, `repos.log`, `repos.branches`, `repos.remote`, `repos.diff`, `repos.read_file`, `repos.diagnostics`) и WRITE-подтверждение (`repos.add`, `repos.commit`, `repos.push`, `repos.pull --rebase`, `repos.fetch`, `repos.checkout`); политика автоматизации §2 сохранена.
- Кнопка «Синхронизировать» (`repos.sync`) — полный пакет as sync.bat: `git add -A` → commit (если есть изменения; пустое сообщение отклоняется) → `pull --rebase` (конфликт → честная подсказка про `git rebase --continue`) → проверка merged PR (локальный `git log --grep`) → `push origin <ветка>`; одно подтверждение WRITE на весь пакет.
- Новая вкладка «Репозитории» (`RepositoriesTab.tsx`): открытие локального репозитория по пути (`.git` обязателен), статус ветки/ahead/behind, история коммитов, ветки (создание/переключение с подтверждением), diff staged/unstaged, пошаговый коммит, просмотр файла.
- `core/plugins/permissions.py`: `sync`-действия мапятся на WRITE; CRITICAL-список очищен от GitHub App-имён.
+12 тестов (пакет sync в bare-remote, обход каталога, одноразовый токен, e2e через PluginManager) — 194 зелёных.
## v.3.8.0 Model (Текущая) — 26.11.2026

### GitHub App setup + Repository Manager UI (Этап 4)

- **Секреты через REST (write-only)** — `PUT /api/plugins/{id}/secrets` (запись), `GET` возвращает только имена ключей, `DELETE /{id}/secrets/{key}`; формат ключа `[A-Za-z0-9_.-]{1,64}`, пустые значения и неверный ключ → HTTP 422; журнал фиксирует только имена (`secret_set`/`secret_deleted`).
- **settings_schema плагина github** — `app_id`, `installation_id`, `organization`, `default_branch` (валидация типов, defaults); версия плагина → 1.1.0.
- **Новая вкладка «🐙 GitHub»** — экран «Подключение»: форма настроек GitHub App (по settings_schema), textarea для Private Key (.pem) с записью секрет write-only, кнопки «Сохранить» / «Проверить подключение» (честная диагностика via `github.test_connection`) / «Удалить Private Key», бейджи health (`settings_configured` / `private_key_stored` / `auth_configured`).
- **Repository Manager** — список репозиториев установки (`github.list_repositories`) с поиском и пагинацией; выбор репозитория открывает браузер: ветки (`github.list_branches`) с пометкой protected, дерево файлов (`github.get_tree`, recursive) с каталог-навигацией и breadcrumbs, просмотр файла (`github.get_file`, base64 → UTF-8).
- **Создание ветки с подтверждением** — `github.create_branch` (WRITE) идёт через Gateway: UI показывает панель подтверждения с параметрами; «Подтвердить» дозывает exec с одноразовым `confirmation_token`, «Отклонить» — reject; повторное использование токена невозможно на уровне ядра.
- **Деградированный режим плагина github** — при недоступных зависимостях клиента (`pyjwt`/`requests`, без них раньше было нечитаемое «initialize() returned False») плагин стартует с локальными capability, `test_connection`/`health` честно сообщают причину и подсказку (`pip install -r requirements.txt`); сетевые операции не регистрируются вовсе, fake-успеха нет (+2 теста).
- **Gate-экран** — если плагин не установлен/остановлен, вкладка показывает статус и кнопку перехода в «Плагины».
- Документация: `docs/PLUGIN_API_CONTRACT.md` §10/§10.1 дополнены secrets-эндпоинтами.

## v.3.7.0 Model (Текущая) — 26.11.2026

### Plugin System v1.0 + GitHub Plugin v1.0 (Этапы 0–1)

- **Plugin Manager** (`core/plugins/`) — реестр, лоадер (импорт как пакет `_plugin_<id>`, без записи в каталог плагина), жизненный цикл DISCOVER→…→UNINSTALL, изоляция ошибок (падение плагина не роняет ядро); реестр персистентен в `data/plugins/registry.json` и переживает рестарт.
- **Permission Manager** — уровни READ/WRITE/CRITICAL; выдача только заявленных в манифесте разрешений; при установке автоматически выдаются только READ; отзыв блокирует вызовы немедленно.
- **Capability Gateway + подтверждения** — операции плагинов выполняются только через `POST /api/plugins/{id}/exec`; auto-READ выполняется сразу, WRITE/CRITICAL создают одноразовое подтверждение (TTL 15 мин, повторное использование отклоняется, mismatch параметров отклоняется).
- **Secret Manager** — секреты per-plugin в `data/plugins/secrets/` (0600 best-effort), никогда не возвращаются API; журнал активности redact'ит известные значения секретов (`***REDACTED***`).
- **REST `/api/plugins/*`** — единый формат `{success, error, code}`; монтирование в `main.py` — 2 строки.
- **GitHub Plugin v1.0** — манифест (15 разрешений), GitHub App: JWT RS256 → Installation Access Token с кэшем и refresh по 401, диагностика подключения; capabilities: test_connection, repositories, tree/file, branches, compare, create_branch (WRITE → подтверждение); Git CLI через allowlist (`git_service.py`, shell=False, таймауты).
- **Frontend** — вкладка «Плагины»: Установленные / Каталог / Разрешения / Активность + панель ожидающих подтверждений (approve/reject).
- **Безопасность** — `guards.CRIT_DIRS` расширена (`core/`, `plugins/`, `data/plugins/`): cleanup не может удалять код плагинов и секреты; `data/plugins/` добавлен в `.gitignore`.
- **Контракты** — `docs/PLUGIN_SYSTEM.md`, `docs/PLUGIN_API_CONTRACT.md` (манифест, жизненный цикл, политики подтверждений, границы доверия v1.0).

Тесты: +48 (`tests/test_plugins.py`, `tests/test_github_plugin.py`, `tests/test_plugins_api.py`: жизненный цикл, права/отзыв, одноразовые подтверждения, redact секретов, изоляция ошибок, путь-траверсал архивов, REST-контракт) — всего 187, все зелёные; `tsc --noEmit` и `vite build` — зелёные.

## v.3.6.3 Model — 26.11.2026

### Agent Engine: P2-12 — настоящий Fast-режим (B59)

- **P2-12 (B59)** — режим Fast больше не ожидает самый медленный запрос: ответ возвращается ПЕРВЫМ успешно завершившим моделям (asyncio.as_completed, остальные запросы отменяются); не ответившие модели не считаются успешными; структурный фейл сохранён (B60); режим Full/судья не изменён

Тесты: +4 (B59: первый готовый, все-фейл, пропуск сбойной модели, не-ожидание медленной) — всего 139, все зелёные.

## v.3.6.2 Model (Текущая) — 26.11.2026

### Patch Engine, API и документация: P2-14–P2-24 / P3-25 (B61–B72)

Исправлено (волна «бэкапы, TypeScript-валидация, честные API, версии»):
- **P2-14 (B61)** — фактическая система резервирования теперь соответствует документации: 1 timestamp-бэкап + `_LATEST.bak` (тройной бэкап с `_verified.bak` убран), ротация — не более 10 timestamp-бэкапов на файл, старые удаляются автоматически
- **P2-15 (B62)** — двухуровневая TypeScript-валидация: в apply перед изменением любого `.ts/.tsx` запускается полная проверка типов `tsc --noEmit` (только локальный tsc: `node_modules/typescript` или tsc из PATH — без сетевых вызовов npx); ошибка типов останавливает транзакцию до записи файлов и бэкапов; недоступный tsc → проверка пропускается
- **P2-16 (B63)** — `/api/patches/apply-all` возвращает честный `success` (false при любой ошибке) вместо всегда-True
- **P2-17 (B64)** — `/api/patches/validate-all` строит пути только через `safe_path()`: подозрительный `target_file` (за пределами проекта) явно помечается ошибкой
- **P2-18 (B65)** — Frontend анализирует ответ `/api/providers/config`: «Сохранено» показывается только при подтверждённом `success`, иначе — красное уведомление с текстом ошибки
- **P2-19 (B66)** — Vite rollback-плагин подключён в `vite.config.js` (`plugins: [react(), tailwindcss(), rollbackPlugin()]`) — баннер отката на `vite-error-overlay` реально активируется
- **P2-20** — frontend-сборка подтверждена: `tsc --noEmit` + `vite build` проходят без ошибок (локально и в CI)
- **P2-21 (B68)** — единый источник версии `version.py` (`VERSION = '3.6.2'`): main.py (status/UI/логи), patch_engine.py (stats), agent_engine.py (логи), package.json, README, ARCHITECTURE
- **P2-22 (B69)** — манифест хранит относительные пути бэкапов (`backups/…` с `/` вместо Windows-абсолютных `G:\Mega\…`); резолвер `_backup_path()` поддерживает и старые абсолютные пути (легаси-манифесты)
- **P2-23** — рабочее дерево Git: информационное наблюдение аудита, синхронизировать через `sync.bat` после мержа
- **P2-24 (B71)** — `config.json` (с возможными API-ключами) добавлен в `.gitignore` — `sync.bat` больше не закоммитит ключи
- **P3-25 (B72)** — заявленный авто-рестарт после `.py`-патча реализован: `POST /api/patches/apply` при успехе создаёт `restart.flag` и возвращает `restart_scheduled: true`; добавлен файл `LICENSE` (MIT); README/ARCHITECTURE приведены к фактическому поведению
- **Бонус** — устранён SyntaxWarning при компиляции `main.py` (raw-строка в GPU-детекте)

Тесты: +15 (B61, B62, B63, B64, B69, B72, B68) — всего 135, все зелёные; `tsc --noEmit` и `vite build` — зелёные.

## v.3.6.1 Model (Текущая) — 23.11.2026

### Управление проектом и провайдерами: P1-06–P1-11 / P2-12–P2-13 (B53–B60)

Исправлено (волна «файловые операции и настройки провайдеров»):
- **P1-06 (B53)** — история операций терялась после перезапуска: PROJECT_HISTORY теперь хранится в `.project-history.json` (атомарная запись через os.replace), при запуске загружается с валидацией; rollback и `/api/project/history` работают после рестарта
- **P1-07 (B54)** — откат `important` ничего не восстанавливал: в историю записываются снапшоты `.project-important.json` до/после; rollback восстанавливает набор важных файлов и отчитывается об этом в сообщении
- **P1-08 (B55)** — архив терял исходный путь и рисковал коллизиями: архивация сохраняет относительный путь (`project_archive/<stamp>/src/utils/config.json`); восстановление возвращает файл на исходное место и запрещает не-архивные и критичные назначения; в ответах операций появилась карта `archive` (оригинал → место в архиве); rollback опирается на структурные бэкапы
- **P1-09 (B56)** — настройки провайдеров сохранялись не в тот файл: `/api/providers/config` писал в config.json, а движок читает settings.json. Теперь единый источник — settings.json; после сохранения движок пересоздаётся с новой конфигурацией, ключи вступают в силу сразу
- **P1-10 (B57)** — пользовательский Ollama URL не использовался при генерации: движок создаёт клиент `ollama.Client(host=…)` из `ollama_url` настроек; генерация, стрим и список моделей идут через него
- **P1-11 (B58)** — режим «Все» опрашивал только первого кандидата: реализован ротационный failover стрима (событие `failover` и переход к следующему кандидату); в автоцепочку добавлены локальные Bionic/LM Studio/Strata (`_get_candidates`)
- **P2-13 (B60)** — ошибка генерации возвращалась как успех: run_task возвращает структуру `{success, result, error, providers}`; `/api/task` отдаёт честный `success: false`; стрим-фолбэк шлёт явное событие `error` со списком не ответивших провайдеров; UI панели совместим
  - **P2-12 (B59)** — режим Fast ждёт все модели: законсервировано (нужен инкрементальный gather); в этой волне не менялось
- `guards`: в CRIT_FILES добавлены `guards.py`, `sync.bat`, `.project-important.json`, `.project-history.json`, `patch_manifest.json`; runtime-файлы состояния добавлены в `.gitignore`
- Тесты: +13 новых (B53–B60) — всего 120


### Серверная оборона: P0-02 / P0-03 / P0-04 (B45–B47)

Исправлено (находки уровня P0 в серверных API панели):
- **P0-02 (B45) — `/api/md` перезаписывал любые файлы**: эндпоинт документации мог написать напрямую в `main.py`, `settings.json`, `agents.json` — мимо Patch Engine, без бэкапа. Теперь чтение и запись разрешены только для `*.md` в корне проекта и в `docs/` (`guards.is_doc_rel`)
- **P0-03 (B46) — массовые операции обходили защиту критичных файлов**: `/api/project/bulk` (archive/delete) теперь проверяет `CRIT_FILES`/`CRIT_DIRS` как и одиночное удаление; проверка стала case-insensitive на случай Windows-ФС (`MAIN.PY`); в одиночном удалении и bulk-удалении/архивации операция невозможна, пока не создана резервная копия; в ответе bulk появилось поле `skipped`
- **P0-04 (B47) — SSRF через `/api/providers/ping`**: URL от клиента больше не уходит в запрос напрямую. Новый gate `guards.validate_url`: только http/https; без `user:pass@`; запрет link-local/metadata (`169.254.169.254`, `fe80::/10`), multicast и reserved-адресов; литералы-IP и DNS-резолв проверяются до запроса. Для известных облачных провайдеров (groq/openrouter/together) URL жёстко закреплён на официальном хосте; на URL из конфигурации клиента секреты больше не отправляются; ключ gemini перенесён из query-string в заголовок `x-goog-api-key`; тот же gate подключён в `/api/lmstudio/models` и `/api/strata/models`
- Новый ui-free модуль **`guards.py`**: единый источник `CRIT_FILES`/`CRIT_DIRS`, `is_critical_rel`, `is_doc_rel`, `validate_url` — импортируется без nicegui/fastapi
- Тесты: 88 → 102 (B45а–d MD-guard, B46 crit/backup-гейты bulk и одиночного удаления, B47 SSRF-gate и отклонение metadata-URL в ping)

### Транзакции патчей: целостность откатов и crash-восстановление (B48–B52)

Исправлено (находки уровня P1 в Patch Engine):
- **B48 (P1-01) — rollback уничтожал пользовательские правки**: перед откатом текущий файл сверяется с checksum применённого патча из манифеста; если файл изменён после применения (или исчез), откат останавливается с явным сообщением и правки не теряются
- **B49 (P1-02) — rollback стал двухфазным**: сначала ВСЕ восстанавливаемые файлы готовятся во временных `.rbk.tmp`-копиях с проверкой контрольных сумм, только затем контролируемая замена; сбой оставляет журнал и состояние, пригодное для повторного отката, а не частично откаченный проект
- **B50 (P1-03) — частичный откат больше не выдаётся за удачный**: если автооткат после ошибки apply восстановил не всё, ответ содержит `rollback_failed` со списком файлов, `rollback_incomplete: true` и предупреждение в error; журнал `patch_journal.json` сохраняется для последующего восстановления
- **B51 (P1-04) — crash-журнал транзакций**: применяется/откатывается по шагам с журналом `patch_journal.json` (tmp + fsync + атомарная замена); при аварийном завершении процесса между файлами после перезапуска `_pe.recover_journal()` на старте `main.py` достраивает транзакцию; в `stats()` появилось поле `locked`
- **B52 (P1-05) — повреждённый манифест больше не «обнуляется» молча**: `load_manifest()` сохраняет копию `patch_manifest.json.corrupt`, переводит движок в режим блокировки изменений (apply/rollback с явной ошибкой); выход — новый эндпоинт `POST /api/patches/manifest-reset`
- Мелочи: ключ Gemini перенесён из query-string в заголовок `x-goog-api-key` (`agent_engine.py`), все строки версии сведены к `v3.6.1`
- Тесты: 102 → 108 (B48 rollback-refuses-edits, B48b refuse-deleted, B49 staging+resume, B50 partial-rollback report, B51 crash-recovery + повторный apply, B52 corrupt-manifest блокировка/сброс)
### Новые локальные провайдеры и единая вкладка «Провайдеры» (патчи 151–160)

- **Новые локальные провайдеры**: в `agent_engine.py` и `main.py` добавлены **Strata** (`http://127.0.0.1:47831/v1`), **LM Studio** (`http://localhost:1234/v1`) и **Bionic AI** (`http://localhost:1235/v1`) с автоподгрузкой списка чат-моделей и фильтрацией `embed`-моделей
- **Рефакторинг «Провайдеры + Модели»**: отдельная вкладка «Модели» убрана из навигации, её функциональность перенесена в единую вкладку **«Провайдеры»** в формате Master–Detail
- **Живой опрос серверов**: добавлены эндпоинты `POST /api/providers/ping` (параллельная проверка доступности, задержки и моделей каждые 5 секунд) и `POST /api/providers/config` (сохранение адресов, портов и API-ключей в `config.json`)

### Потоковая консоль (SSE) и улучшенный UX (патчи 144–158)

- **SSE-стриминг в консоли**: добавлен `stream_task` в `agent_engine.py` и `/api/task/stream` в `main.py` с живым выводом ответа, метриками скорости (`tok/s`, `TTFT`, время, токены), отменой (`AbortController`) и повтором последнего запроса
- **Улучшение ввода и вывода**: отправка сообщения переведена на `Enter` (`Shift+Enter` — новая строка); в модель передаётся только новый фрагмент текста после последнего ответа (`lastEndRef`), очищаются тройные кавычки Markdown и сжимаются лишние пустые строки; высота рабочей области подогнана под экран без вертикального скролла

### Шапка, подвал, мониторинг памяти и автопатчи (патчи 146–161)

- **Шапка и подвал**: в шапке кнопка «События» заменена на **MD**; в правую часть подвала перенесены индикаторы **RAM** и **VRAM** со шкалой заполнения памяти (`/api/system/resources`) и кнопка **Перезапуск** с векторной SVG-иконкой
- **Автоматизация патчей и лаунчер**: добавлено сканирование папки `Загрузки`, модальное окно обнаружения новых патчей с возвратом на активную вкладку, автоархивация применённых патчей, тихий автоперезапуск при изменении `.py`-файлов и защита `BROWSER_OPENED` в `launcher.bat` от открытия лишних окон браузера
- **Версионирование**: версия панели и всей документации обновлена до **`v.3.6.1 Model`**

---

## v3.6.0 — 23.11.2026

### Декомпозиция: движок патчей вынесен из UI

- **Новый модуль `patch_engine.py`**: чистое ядро (safe_path, two-phase apply, TX_LOCK, expected_sha, манифест, бэкапы) — импортируется без NiceGUI/FastAPI; тесты больше не тянут UI
- **`main.py` (~870 строк)**: только UI-слой — REST-эндпоинты, аналитик проекта, логи; имена движка реэкспортированы для совместимости
- **`s_verify_108`/`s_dump`**: читают движок из `patch_engine.py`, а не из `main.py`
- **`CRIT_FILES`**: добавлен `patch_engine.py` (защита от удаления через панель)
- **Новый тест** `test_engine_module_is_ui_free`: импорт `patch_engine` в свежем интерпретаторе не тянет nicegui/uvicorn/fastapi
- **ARCHITECTURE.md**: компоненты, известные долги (CORS/версия/декомпозиция/CI) синхронизированы с 3.5.3

### CI и гигиена репозитория

#### Добавлено
- **CI** (`.github/workflows/ci.yml`): джоба `engine` — `pytest tests` на Python 3.12; джоба `frontend` — `npm ci` → `tsc --noEmit` → `vite build` на Node 20. Запуск на push в `main` и на PR

#### Изменено
- **Чистка корня**: удалены 43 одноразовых дев-скрипта и дампы (`fix_*`, `apply_*`, `diag_*`, `make*`, `show_*`, `*_patch*.py`, `restore_run_task.py`, `main.py.backup_before_project_fix`); вся история доступна в git-логе. `tester.docx` перенесён в `docs/`. `setup_rollback.py` оставлен в корне (генератор `rollback.html`, который сервируется из `BASE`)
- **README**: исправлена битая ссылка `docs/PATCH_FORMAT.md` (файл не существует) — теперь указывает на раздел PATCHMASTER в `USER_GUIDE.md` и живой пример `patch/143.json`

### Оборона производителя патчей: волна 3 — тампер-детект, дубликаты, строгий diff

#### Исправлено (все — реальные дефекты, вскрытые новыми тестами)
- **B40 — подменённый бэкап не обнаруживался при откате**: rollback восстанавливал содержимое из `backups` без сверки с манифестом — злоумышленник (или сбой диска), переписавший `.bak`, подсовывал под откат произвольный контент. Теперь rollback работает по схеме verify-first: в манифесте фиксируется `backup_sha` (sha контента ДО apply), и ВСЯ целостность (safe_path, существование, контрольная сумма) проверяется ДО первой записи на диск. Несовпадение → откат отказывает, файл не тронут, запись в манифесте не снята
- **B43 — повторное применение патча не отвергалось**: apply того же `patch_id` дважды дублировал записи в манифесте и портил цепочку откатов. Теперь повторное применение отвергается по `applied`; после rollback (где запись снята с `applied`) переприменение разрешено — это штатный путь «накат → откат → накат»
- **B44 — `apply_diff` молча принимал мусор**: пустой diff, текст без валидных `@@`-ханков и ханки без единой строки `-`/`+` проходили и (в зависимости от кода) делали пустые записи в манифесте. Теперь все три случая вызывают понятный `ValueError` ещё до транзакции

#### Добавлено (тесты, 81 → 88)
- **B40** (`test_engine.py`): подмена файла бэкапа → откат отказывает с ясно указанной причиной, целевой файл не тронут, запись не снята; нетронутый бэкап → откат проходит штатно
- **B40b**: полный apply→rollback при включённом `backup_sha` — обратная совместимость
- **B41** (`test_patching_hardcore.py`, `TestMidTransactionDefense`): create-цель появилась между `compute_ops` и транзакцией → отказ «появился во время транзакции», чужой файл не тронут, манифест пуст
- **B42**: диск заполнился (OSError 28) при записи tmp второго файла → полный откат (create-файлы удалены), манифест пуст, `*.tmp` не осталось
- **B43/B43b**: дубликат `patch_id` отвергнут; после rollback переприменение разрешено
- **B44**: корпус мусорных diff (пустой, без `@@`, битые заголовки, ханки без строк) → внятные `ValueError`, транзакция не открывается

### Оборона производителя патчей: волна 2 — откат и транзакции

#### Исправлено (все — реальные дефекты, вскрытые новыми тестами)
- **B32 — ложный «A-02»: откат цепочки восстанавливал дважды одно и то же**. Список `backups` в манифесте собирается в порядке `[ts.bak, ts_verified.bak, _LATEST.bak]`, поэтому `b[-1]` — это `_LATEST.bak`, который перетёрла каждая последующая операция: rollback цепочки p4→p3→p2 после первого отката «застревал» на состоянии p3. Теперь берётся первый timestamp-бэкап операции (не перетирается), `_LATEST.bak` — только фоллбек для legacy-записей
- **B39 — остатки tmp после отказа середины записи**: в `except`-блоке `.tmp` чистился только у уже записанных файлов; у сбойного tmp остался навсегда. Теперь tmp-мусор чистится по всем запланированным целям

#### Добавлено (тесты, 71 → 81)
- **B32** (`test_engine.py`): цепочка из 3 откатов — каждый шаг возвращает ровно предыдущее состояние; исчерпанный манифест отказывает
- **B33**: rollback микс-патча — созданные файлы удаляются, изменённые восстанавливаются
- **B34**: бэкап из манифеста удалён с диска → отказ, файл не тронут, запись манифеста не снята
- **B35**: legacy-запись манифеста (без `operations`, через `_LATEST.bak`) откатывается — обратная совместимость
- **B36**: cap-обрезка манифеста (101-й патч) — последние записи целы, rollback работает
- **B37/B38** (`test_patching_hardcore.py`, `TestConcurrency`): 2 потока в один файл — контент только целиком одна из версий (torn write невозможен), манифест без потерь; 10 потоков на отдельные файлы — все 10 записей в манифесте
- **B39** (`TestCrashHygiene`): отсутствие `*.tmp` после фазы 1, после отказа `os.replace` середины записи и после успеха

### Оборона производителя патчей (волна 1)

#### Исправлено (все — дефекты, найденные при подготовке новых тестов)
- **B25 — path traversal через `filename`**: `find_patch_file` подставлял `filename` из payload в `os.path.join(PATCH_DIR, ...)` без `safe_path` — панели применяют `payload` напрямую, так что `filename: '../../evil.json'` загружал тело патча из произвольного JSON на диске. Теперь только `basename` + обязательное `.json` + только внутри `PATCH_DIR`
- **B26 — неатомарная запись манифеста**: `save_manifest` писал обычным `open('w')` — сбой в момент записи обрезал манифест, и история откатов терялась молча (падение до пустых дефолтов в `load_manifest`). Теперь tmp + `os.replace` + fsync, сбой не трогает живой манифест
- **B27 — частичный отказ бэкапа глотался**: `backup()` копировала 3 файла с `except: pass` — при отказе 2-й копии применялся патч с неполным набором бэкапов, обходя гейт A-01. Теперь all-or-nothing: любая ошибка копирования → пустой набор → A-01 корректно штатно прерывает патч
- **B28 — hardening `safe_path`**: отклоняются пустая строка/None, backslash-сепараторы и drive-буквы Windows (`C:/...`, `C:\...`)

#### Добавлено (тесты, 63 → 71)
- **B25**: traversal через `filename` в `resolve` запрещён; **B25b**: легитимная загрузка тела патча с диска по `patch_id` сохранена
- **B26**: crash-инъекция в запись манифеста — старое состояние цело, `.tmp` не остаётся
- **B27**: падение `shutil.copy2` → apply отказывается целиком, файл не изменён
- **B28**: отрицательные случаи `safe_path` (backslash, drive, empty); **B29**: pin-тест — symlink из песочницы наружу режется realpath-контейнментом
- **B30/B31** (`test_patching_hardcore.py`): чистота dry-run — `preview_patch`/`test_apply` байтно не меняют ни файлы, ни бэкапы, ни манифест (валидный multi и частично-битый сценарии)

### Версионирование

- **3.5.3 → 3.6.0**: минорный скачок из-за ощутимых архитектурных изменений (движок патчей вынесен в ui-free `patch_engine.py`, добавлен CI). Синхронизированы все носители строки версии: шапка `main.py`, `/api/status`, стартовый лог, NiceGUI-хедер, React Header/Footer, README, ARCHITECTURE.md
- **Фикс дрейфа версии UI**: видимые строки версий панелей оставались захардкоженными на v3.5.2 при бэкенд-версии 3.5.3 — теперь все строки синхронизированы в пределах одного изменения

## v3.5.3 HARDENED — 22.11.2026

### Доработка системы патчей и закрытие ревью-дефектов

#### Движок
- **Неоднозначный `search_and_replace`**: точный путь замены снова падает при нескольких вхождениях подстроки, fallback по trailing-пробелам тоже; раньше молча заменялось первое вхождение (B20, тест `test_OK_search_replace_ambiguous` снова зелёный)
- **`expected_sha`**: опциональное поле операции; SHA-256 файла на момент начала патча; несовпадение отвергает патч целиком (B20)
- **Re-check диска**: между фазой расчёта и записью диск перечитывается и сверяется с базовым SHA — файл, изменённый вне панели, отменяет весь патч (B21)
- **`TX_LOCK`**: `apply_patch` и `rollback` сериализуются RLock'ом — одна транзакция одновременно, защита от двойного клика и параллельных HTTP-запросов (B24)
- **`get_engine`**: инициализация снова внутри лока (исправлен сломанный double-checked locking)
- **`compute_new`**: возвращает `(path, new, base, err)` — базовый SHA живёт в op-словаре

#### Безопасность
- **Path traversal закрыт**: `/api/patches/delete` и `/api/patches/archive` берут `os.path.basename` + твёрдое требование расширения `.json`; `rollback()` валидирует `target_file` из манифеста через `safe_path` (B22)
- **CORS**: `allow_origins` вместо `*` (localhost + 127.0.0.1 на 5173/8080)
- **Vite dev-server**: слушает `127.0.0.1` вместо `0.0.0.0`

#### Роуты и зависимости
- `/api/patches/stats` больше не перекрыт `s_pvalidate_all`; `validate-all` зарегистрирован один раз (B23, `s_pstats` снова жив)
- `requests>=2.31.0` добавлен в `requirements.txt` (использовался транзитивно с самого начала)
- `package.json`: имя `drmaicu`, удалён несуществующий `uuid@^14`

#### Документация
- README/CHANGELOG синхронизированы с реальностью: 62 теста (B1–B24), описание механик `TX_LOCK`/`expected_sha` соответствует коду

## v3.5.2 HARDENED — 19.11.2026

### Закалка движка патчей (патчи 080–082)
После трёх итераций рефакторинга движок патчей достиг промышленного уровня. 19 регресс-тестов покрывают все найденные критические дефекты.

#### Добавлено (патч 082)
- **Замок транзакций** (`PATCH_LOCK`): одна транзакция одновременно, защита от двойного клика (B12)
- **Детект устаревшего кода** (`MAIN_HASH`): ядро сверяет хеш `main.py` при старте и перед применением; отказ с ошибкой, если код изменился на диске (B19)
- **`expected_sha`**: опциональное поле операции для защиты от перезаписи из устаревшей вкладки браузера (B13)
- **Идемпотентность `search_and_replace`**: если замена уже применена, операция возвращает содержимое без изменений вместо ошибки (B17)
- **Ротация манифеста**: последние 100 записей `applied` / 500 записей `history` вместо бесконечного роста (было 2500+ строк, +296 за патч) (B14)
- **`sha_file()`**: побайтовый SHA-256 файла для детекта изменений и `expected_sha`

#### Изменено (патч 082)
- **Бэкапы**: 1 копия с уникальным именем по пути (`src__App.tsx_<ts>.bak`) + ротация последних 10 вместо тройного бэкапа (`_verified.bak` + `_LATEST.bak`) (B16)

#### Исправлено (патч 081)
- **Накопление операций над одним файлом** (B18): `compute_ops` теперь складывает последовательные операции в кэше, а не читает файл заново для каждой. 20 операций над `main.py` дают 1 запись и 1 бэкап, а не 20 записей и 60 бэкапов. Это корневой баг, из-за которого 90% каждой мультиправки терялось.
- **Дедупликация записей**: в `apply_patch` добавлена дедупликация по файлу перед фазой записи.
- **Путь к `tscheck.cjs`**: теперь вычисляется от `main.py`, а не от `BASE` (исправление для `pytest` с `tmp_path`).

#### Исправлено (патч 080)
- **Дифф-движок**: хвостовой `
` в diff больше не создаёт фантомную пустую строку контекста (B1); CRLF в diff больше не внедряет `
` в файл (B2); чистая вставка `-N,0` вставляет после строки, а не до (B3)
- **Тихий пропуск ханков**: если `old` не найден, операция теперь падает с ошибкой, а не молча пропускается (B4, B5)
- **Коллизии имён бэкапов**: имена строятся от относительного пути с микросекундами, а не от `basename` (B6)
- **Откат сбойного файла**: `written.append()` теперь выполняется до проверки контрольной суммы, поэтому файл, не прошедший проверку, корректно откатывается (B7)
- **Валидация перед записью**: добавлена валидация синтаксиса для каждого файла в фазе 1 (B8)
- **Песочница путей**: `safe_path()` отклоняет `../` и абсолютные пути в операциях и файловых эндпоинтах (B9)
- **Очистка**: бэкапы больше не помечаются как «критичные», анализатор корректно видит их как `backup` (B10)
- **Байтовый SHA и переносы строк**: контрольная сумма считается по байтам, файлы сохраняются с исходным типом переносов (B11)

#### Тестирование (патч 080)
- **19 регресс-тестов** в `tests/test_engine.py` покрывают дефекты B1–B19. Тесты работают в `tmp_path` и не трогают реальный репозиторий.
- **CLI-аппликатор** `apply.py`: применяет патчи со свежим импортом `main.py`, исключая применение устаревшим кодом из памяти панели.
- **Preflight-скрипт** `080.py`: проверяет, что каждый `find` патча встречается в целевом файле ровно 1 раз до применения.
- **`make080c.py`**: автоматически исключает уже применённые операции (проверка `replace in src` + `find`), что сделало патчи идемпотентными на уровне скрипта.
- **`fix082.py` / `make082.py`**: извлекают реальные фрагменты кода из живого `main.py` вместо хардкода строк с угаданными отступами.
- **`make080c.py` / `fix_op7.py`**: точечные скрипты для пересборки операций с правильными якорями.

---

## v3.5.1 SEARCH-AND-REPLACE — 19.11.2026

### Повышение надёжности патчинга и UI
- **Новая операция `search_and_replace`**: альтернатива `unified_diff` для точечных замен. Автоматически нормализует переносы строк (CRLF ↔ LF), что полностью исключает ошибки «Подстрока не найдена» из-за различий в кодировках ОС.
- **Улучшение верхней панели**: все 7 кнопок навигации приведены к единому стилю.
- **Диагностика мульти-патчей**: сообщения об ошибках указывают фрагмент несовпавшей строки для быстрой отладки.
- **Preflight-проверка**: скрипт `080.py` проверяет применимость всех операций патча до применения.
- **Идемпотентность на уровне скрипта**: `make080c.py` исключает уже применённые операции, проверяя наличие `replace` в файле.
- **Извлечение реальных фрагментов**: `fix082.py` читает живые якоря из `main.py` вместо угадывания отступов.
- **Точечные скрипты**: `fix_op7.py` применяет ротацию манифеста с корректным якорем (8 пробелов внутри `try:`).

---

## v3.5.0 MULTI-ATOMIC — 18.11.2026

### Революция в надёжности
- **Мультифайловые патчи**: массив `operations` для изменения нескольких файлов одной транзакцией.
- **Двухфазный атомарный коммит**: Фаза 1 — валидация всех файлов до записи; Фаза 2 — бэкап, запись, проверка SHA-256. При любой ошибке — полный откат.
- **Железобетонный движок `unified_diff`**: поиск по содержимому вместо номеров строк, защита от неоднозначного контекста, fuzzy-допуск.
- **Умная очистка проекта**: эвристический анализатор помечает пустые файлы, кэш, дубликаты и устаревшие версии.
- **Перезапуск из панели**: кнопка в шапке через `restart.flag` и watchdog-лаунчер.
- **Операция `create`**: создание новых файлов с отказом при существующем.
- **Типы операций**: `unified_diff`, `full_replace`, `create`, `search_and_replace`.

---

## v3.4.2 CONTEXT-DIFF — 18.11.2026
- Переписан движок `apply_diff`: поиск уникального совпадения контекста, предотвращающий вставку кода не туда.
- Идемпотентность: повторное применение патча не создаёт дубликатов.
- **Fuzzy-допуск**: игнорирование хвостовых пробелов для «съехавших» блоков.
- **Защита от неоднозначности**: при нескольких совпадениях патч отклоняется.
- **Подробные ошибки**: указание номера ханка и фактического содержимого файла.

---

## v3.4.1 CLEANUP-FIXED — 15.11.2026
- Исправлена логика анализатора очистки: правила (`_v3.0.4.py`, `_fixed`, `_ru`) работают во всех подпапках (`public/`, `docs/`), а не только в корне.
- **Дедупликация**: поиск копий по MD5-хешу с сохранением оригинала.
- **Эвристики удаления**: пустые файлы, системный мусор (`.DS_Store`, `Thumbs.db`), временные файлы.
- **Безопасное удаление**: перемещение в `project_archive/` с датой вместо удаления.
- **Пометка важных файлов**: защита от случайного удаления через `important`.
- **Визуальные бейджи**: цветовая маркировка категорий в панели.
- **Статистика очистки**: счётчики `delete` / `review` в шапке.
- **Режим очистки**: отдельный режим с подсветкой файлов для удаления.
- **Превью файла**: просмотр содержимого перед удалением/архивированием.
- **Переключатели категорий**: показ/скрытие критичных, важных, мусора, дубликатов.
- **Сохранение позиции прокрутки**: при обновлении списка файлов.
- **Восстановление прокрутки**: после перезагрузки страницы.
- **Таймеры обновления**: Ollama (5с), логи (3с), модели (10с), патчи (5с).
- **RAM/VRAM мониторинг**: отображение использования памяти моделями в шапке.
- **Магазин агентов**: импорт предустановленных агентов.
- **Фильтры провайдеров**: все/онлайн/оффлайн.
- **Управление задачами**: добавление, приоритеты, категории.
- **Анализ кода**: список проблем с исправлениями.
- **Редактор документации**: правка MD-файлов прямо из панели.
- **Логи в реальном времени**: просмотр логов ядра.
- **Статистика патчей**: всего/применено/ожидают/ошибки/бэкапы.
- **Откат последнего патча**: восстановление из бэкапа.
- **Архивация патча**: перемещение в `patch/archive/`.
- **Применить все патчи**: массовое применение ожидающих патчей.
- **Превью патча**: просмотр изменений перед применением.
- **Валидация синтаксиса**: проверка до записи.
- **Манифест патчей**: история применённых патчей и откатов.
- **Тройной бэкап**: `.bak`, `_verified.bak`, `_LATEST.bak` перед каждой модификацией.
- **Автооткат**: при несовпадении контрольной суммы.
- **Контекстный поиск**: защита от «уехавших» патчей.
- **Нормализация переносов**: обработка CRLF/LF в `search_and_replace`.
- **Перезапуск системы**: из панели через `restart.flag`.
- **Watchdog-лаунчер**: автоматический перезапуск при падении.
- **Мониторинг портов**: 8080 (ядро) и 5173 (фронтенд).
- **Обработка флага перезапуска**: `restart.flag` создаётся панелью.
- **Убийство зависших окон**: по заголовкам `drmAIcu Core` / `drmAIcu UI`.
- **Чистый старт**: лаунчер убивает старые процессы перед запуском.
- **Зависимости**: автоустановка `node_modules` при отсутствии.
- **Создание папок**: `patch/`, `logs/` при первом запуске.
- **Проверка версий**: `python`, `node`, `npm` при старте.
- **Диагностика**: `diag.bat` генерирует отчёт в `report.txt`.
- **Синхронизация**: `sync.bat` для `git add/commit/push`.
- **Конфигурация**: `settings.json` с ключами провайдеров.
- **6 провайдеров**: Ollama, Groq, OpenRouter, Gemini, Together, HuggingFace.
- **Fast/Judge режимы**: быстрая генерация или мульти-модельный выбор.
- **Автоматический retry**: при таймаутах и ошибках сети.
- **Параллельные запросы**: `asyncio.gather` для всех моделей.
- **Судья**: выбор лучшего варианта по критериям.
- **Логирование**: подробные логи каждого запроса.
- **Статус провайдеров**: онлайн/оффлайн/ошибка в панели.

---

## v3.4.0 PATCHMASTER — 15.11.2026
- Система автопатчей через папку `patch/`.
- Вкладка «Патчи» с превью, применением и откатом.
- Атомарная замена файлов с тройным бэкапом.
- Валидация синтаксиса до применения.
- Манифест применённых патчей (`patch_manifest.json`).

## v3.3.0 — 15.11.2026
- Реальная отправка задач в ИИ через `/api/task`.
- Реальные логи с Python-ядра через `/api/logs`.
- Новая вкладка «Модели» (скачивание и просмотр Ollama).

## v3.2.0 — 10.10.2026
- Управление агентами с магазином.
- Улучшенные провайдеры с мониторингом RAM/VRAM.
- Анализ кода с предложениями по исправлению.

## v3.19.22 (draft, не релизнута) — lane14 SKILL-IMPORT (issue #134, ветка `vibe/lane14-skill-import-r076-df2011`) — R-076 DONE + фиксы аудита R-067 (только `core/skills/**`)

### Lane14 SKILL-IMPORT — R-076 (SKILL-04): импорт пакетов без доверия к коду (import-before-trust)
- **Новый `core/skills/import_guard.py`**: scan пакета (dir/.zip) fail closed — allowlist файлов (`skill.md`+`tool.schema.json`[+`manifest.json`]), symlink/reparse, zip-traversal/symlink-entries/dup, лимиты размеров; sha256 файлов + content hash; unified diff; `validate_skill_files` (frontmatter + JSON Schema + contract v2); `verify_manifest` (если manifest.json есть — подпись+hash проверяются ВСЕГДА, fail closed); `sandbox_verify` (lazy `core.sandbox.verify_package`, недоступен → `sandbox_unavailable`); `ReviewTokenStore` — single-use review token, TTL 15 мин, привязка к source+content hash.
- **`core/skills/manager.py`**: `preview_import(source)` — diff-просмотр ДО установки без единой записи + review_token; `import_package(..., review_token=None, sandbox_verified=False)` — review_token single-use (`review_token_invalid` при replay/чужом пакете), manifest verified → signed, sandbox fail closed, staging → rev-бэкап → запись → **rev/validate обязателен** (повторный sha256 vs пакет, mismatch → rollback `hash_mismatch`), index.json `{files, rev, revs≤50, signed, manifest_hash, content_hash}` + audit `import` (provenance); `validate_installed(name)`; импортированный пакет без явного access → **default READ**; `capabilities()` отдаёт нормализованный `level` (фикс R-067 doc-vs-code в своих файлах).
- **`api/routes_skills.py`**: `POST /api/skills/import/preview`, `POST /api/skills/import` (+`review_token`), `GET /api/skills/{name}/verify` (rev/validate установленного: sha256 vs index.json); mutating — под origin-guard SEC-01.
- **UI**: SkillsTab — панель импорта Preview (diff + checks injection/manifest/sandbox + review_token) → Импорт (с token), per-skill 🛡 Verify, rev/signed-бейджи в index; `useSkills.ts` (`previewImport`, `importPkg(source, reviewToken?)`, `verify`), `services/skills.ts`, `types/index.ts` (`SkillImportPreviewResult`, `SkillVerifyResult`, `SkillImportChecks`, `level`, `rev/revs/signed`).
- **Фиксы аудита R-067** (только `core/skills/**`; `core/plugins/**` и gateway в engine не тронуты): `GET /api/skills/capabilities` → `level` = нормализованный класс доступа, не строка permission.
- **Файлы**: новые `core/skills/import_guard.py`, `tests/test_skills_import_guard.py` (18); расширены `core/skills/{manager,models,marketplace}.py`, `api/routes_skills.py`, `src/{types/index.ts,services/skills.ts,hooks/useSkills.ts,components/tabs/SkillsTab.tsx}`, `docs/SKILLS.md` (§8 + §2/§3); ROADMAP_CONSOLIDATED §8.3 R-076 → DONE + §13 LANE14-SKILL-IMPORT. Версия НЕ повышена (релиз после merge lane14 → v3.19.22).
- **Проверка**: `pytest tests/test_skills_* -q` (99 passed, из них 18 новых), `npm run typecheck`, `npm run build` — зелёные; CI зелёный (pytest ubuntu+windows + typecheck/build).
---
## LANE15-MCP-SERVER (draft, issue #135) — 29.11.2026 — R-079 → DONE (ветка `vibe/lane15-mcp-server-r079-df2011`)
- **R-079 · drmAIcu как MCP-сервер — экспорт ТОЛЬКО READ (fail closed)**: новый `core/mcp/capability_export.py` — mapping capability → MCP tool schema с обязательной классификацией (`export_class`: только класс read; write/critical/unknown → blocked, не экспортируются); свои READ tools `drmai_*`: `drmai_diagnostics` (версия/платформа, Gateway capabilities по уровням, внешние MCP-servers, identity), `drmai_updates_status` (read-only состояние обновлений из `core/updater`: versions/progress/journal-статус/`update_available`, без process lock), `drmai_repos_*` (repos READ — делегирование в Gateway capabilities `repos.*`); поверх — Gateway READ capabilities в `core/mcp/server.py` (`tools/list` = Gateway READ + `drmai_*`; `tools/call` повторно классифицирует → fail closed -32602; ответ проходит redaction).
- **`core/mcp/server.py` / `auth.py`**: stdio-аудит `tools/call` — в stderr (stdout только JSON-RPC), obs-событие `mcp.server.tool_call`; `auth.export_read_only`; `core/mcp/__init__.py` — описание модуля.
- **Секреты/redaction (SEC-02/OBS-01)**: только через `core/plugins/secrets.py`; `capability_export.redact` = `api.shared.redact_text` + SecretManager.redact по `mcp.*` secrets — значения не попадают в ответы `tools/call` и логи.
- **Transports**: stdio (`python -m core.mcp.server`) + SSE/streamable HTTP (`POST /api/mcp/rpc`, `GET /api/mcp/sse`).
- **REST (read-only)**: `GET /api/mcp/server/tools` (экспортируемые READ tools: name/capability/permission/cls/source/inputSchema), `GET /api/mcp/server/export` (манифест: protocol_version, transports stdio + http rpc/sse, read_only stage, ide_config, tools_count, identity) — `api/routes_mcp.py`.
- **UI**: `McpTab.tsx` — секция «Экспортируемые READ tools — R-079» (таблица tool→capability→class + вызов через `POST /api/mcp/rpc`); `src/services/mcp.ts` (+`fetchMcpServerTools`/`fetchMcpServerExport`/`callExportedMcpTool`), `src/types/index.ts` (`McpExportedTool`, `McpServerToolsInfo`, `McpServerExportInfo`).
- **Файлы**: новые `core/mcp/capability_export.py`, `tests/test_mcp_server_export.py` (12 тестов: fake MCP client — stdio subprocess + e2e REST через TestClient, внешний fake MCP-server из `tests/mcp_fake_server.py`); расширены `core/mcp/{server,auth,__init__}.py`, `api/routes_mcp.py`, `src/components/tabs/McpTab.tsx`, `src/services/mcp.ts`, `src/types/index.ts`, `docs/MCP_INTEGRATION.md` (§3 rows + §8), `docs/ROADMAP_CONSOLIDATED.md` (§8.3 R-079 → DONE + §13 LANE15-MCP-SERVER).
- **Версия НЕ повышена** (релиз v3.19.22 — после merge lane15); проверка: `pytest tests/test_mcp_* tests/test_docs_hygiene.py` green, `npm run typecheck` + `npm run build` green.
## LANE16-VOICE (draft, issue #136) — 29.11.2026 — §8.4 R-080/R-081/R-083 → DONE (ветка `vibe/lane16-voice-fb847e`)
- **R-080 · STT-аудит AUDIT→DONE** — новый `core/voice/stt_audit.py`: матрица «модель → поддержка» (ru/WER-оценка/disk/params/VRAM/latency/RTF/роль), бенчмарк tier'ов на сэмплах (WER, latency p50/p95, RTF — только локально, local_only), рекомендации (preferred tier по свободной VRAM, long-audio → large-v3, ADR-14), отчёт `data/voice/stt_audit.json` (в .gitignore, не коммитится); REST `GET /api/voice/audit` + `POST /api/voice/audit/run`; дефолтные цели `asr.audit` (wer_target 0.12, p95_ms_target 1500) в `core/voice/store.py`.
- **R-081 · микрофонный канал DONE** — новый `core/voice/channel.py`: PCM16 → VAD (R-034) или push-to-talk → сегмент → WAV (stdlib `wave`) → ASR `local_only=True` (`core/voice/asr.py`: при local_only cloud fallback НЕ вызывается — аудио не покидает машину; cloud — только явный opt-in R-037 вне канала); индикация записи (`state().recording`, gauge `voice.channel.recording`), метрики `voice.channel.frames/segments/ptt`, journal kind `channel`; REST `GET /api/voice/channel/state`, `POST /api/voice/channel/push|reset`.
- **R-083 · локальный TTS-ответ DONE** — `tts.enabled` (отключаемый) + `TTSEngine.status()` в `core/voice/tts.py`, voice из каталога, speed clamp min/max, `speak_answers` → `loop.synthesize_answers` (озвучка ответа агента); REST `GET /api/voice/voices`, `POST /api/voice/tts/config` (voice валидируется по каталогу, speed клампится).
- **Файлы lane16**: `core/voice/{stt_audit,channel}.py` + правки `asr.py`/`tts.py`/`store.py`/`__init__.py`; `api/routes_voice.py` (новые эндпоинты; mutating — origin-guard); `src/components/tabs/VoiceTab.tsx` + новый `src/services/voice.ts` + `src/types/index.ts`; `docs/VOICE.md` (секции R-080/081/083); `.gitignore` (`data/voice/stt_audit.json`); `docs/ROADMAP_CONSOLIDATED.md` §8.4 → DONE + §13 append.
- **Тесты**: `tests/test_voice_stt_audit.py` + `tests/test_voice_channel.py` (моки ASR/TTS/аудио, без скачивания моделей; e2e REST slim-окружение, origin-guard 403 без Origin, `/api/security/audit` покрывает новые mutating-роуты); voice-тесты 70 passed; `npm run typecheck` + `npm run build` чисто.
- **Версия НЕ повышена** (запрещённая зона lane16 — релиз v3.19.22 после merge — владелец релиза).
### Lane18 SCREEN-UIA — issue #138, ветка `vibe/lane18-screen-uia-r085-r086-df2011` (draft PR)
- **R-085 · SCR-01 (AUDIT→DONE)** — аудит UIA/pywinauto на Windows: новый `core/screen/uia_audit.py` — read-only enumeration UIA-дерева (без Invoke/действий на экране, CRITICAL-gate не требуется), матрица «приложение → доступно» (yes/partial/no) + рекомендации, где нужен vision-fallback; отчёт `data/screen/uia_audit.json` (машинно-генерируемый, .gitignore, redaction SEC-02); `UIABackend.walk()` + инъекция `client=` в `core/screen/automation.py`; REST `api/routes_screen_auto.py`: read-only `GET /api/screen-auto/uia/audit`, mutating (origin-guard) `POST /api/screen-auto/uia/audit/run`; UI — панель «UIA-аудит» в `AutoTab.tsx`; OBS `screen.uia.audit.*`.
- **R-086 · SCR-02 (OPEN→DONE)** — vision-контур + индексация экрана: новый `core/screen/index.py` — скриншот → локальная VLM (Qwen2-VL tiers, VRAM-aware pick_tier) → структурированный контур (элементы с bbox 0..1/bbox_abs, text, state) → `data/screen/index/{latest.json,entries/}` (atomic, retention, .gitignore); VRAM-aware: refresh под lock + read-only снапшоты obs VRAM и router matrix (`guards.load_json_storage`, без записей); REST `api/routes_screen.py`: read-only `GET /api/screen/index/{status,latest,query}`, mutating (origin-guard) `POST /api/screen/index/refresh`; UI — панель «Vision-индекс» в `ScreenTab.tsx`; OBS `screen.index.*`.
- **Файлы**: новые `core/screen/uia_audit.py`, `core/screen/index.py`, `tests/test_screen_uia_audit.py`, `tests/test_screen_vision_index.py` (28 тестов, моки без моделей/экрана); расширения `core/screen/__init__.py` (INDEX_DIR/UIA_AUDIT_PATH, конфиг-секции uia/index), `core/screen/automation.py`, `api/routes_screen.py`, `api/routes_screen_auto.py`, `src/types/index.ts`, `ScreenTab.tsx`, `AutoTab.tsx`, `.gitignore`, `docs/SCREEN.md`, `docs/SCREEN_AUTOMATION.md` §9, `docs/ROADMAP_CONSOLIDATED.md` (§8.5 R-085/R-086 → DONE + §13 LANE18-SCREEN-UIA).
- **Версия НЕ повышена** (запрещённая зона lane18; релиз v3.19.22 — после merge, владелец). CRITICAL-gate не ослаблен: аудит/индекс — read-only по экрану, любое действие — через gate (R-049).
- **Проверка**: `pytest tests -q` — 1092 passed, 1 skipped (новые screen-тесты: 28), `npm run typecheck` + `npm run build` — чисто.
## v3.19.22 Model — LOCAL-CORE (§8.2 R-069..R-072, lane17, issue #137) — запланировано релизом v3.19.22
- **R-069 · LOC-02 — единый профиль локального провайдера**: `core/providers_profile.py` (single source of truth; `agent_engine.PROVIDER_PROTOCOL_META` строится оттуда — unification AI-02), probe/health (SSRF-guard), TTFT-агрегаты из `core.obs`, деградации; REST `GET /api/providers/profiles`, `GET /api/providers/policy`, `POST /api/providers/probe`; UI ProvidersTab `LocalCorePanel`.
- **R-070 · LOC-03 — ADR-09 ACCEPTED, local-first по умолчанию**: engine `_get_candidates` — локальные первые, cloud только при opt-in `allow_cloud` (пометка `[ADR-09]` в логах + бейдж/toggle в ProvidersTab); matrix `lookup` поддерживает `allow_cloud: false`.
- **R-071 · LOC-04 — VRAM/resource-менеджмент**: `resource_view()` + VRAM-claims с приоритетами screen>voice>agents>router через ResourceGovernor; `unsupported ≠ 0` (OBS-01); REST `/api/models/resources/*`; UI ModelsTab `ResourcesPanel`.
- **R-072 · LOC-05 — модельный реестр**: `core/model_registry.py` (size/quant/last_used/usage_count/purposes chat|vision|STT/TTS/code), `data/models/registry.json` (envelope STORAGE_CONTRACT §8.1, fail closed; runtime в .gitignore, в git — README); `touch()` из каждого `_record_run`; REST `/api/models/registry/*`; UI-редактор в ModelsTab `RegistryPanel`.
- **SSRF**: закрыт gap аудита R-066 п.4.1 — `validate_url` в `/api/bionic/models` и `/api/ollama/models`.
- **Тесты**: `tests/test_providers_profile.py`, `tests/test_model_registry.py` (fake-server probe, SSRF, claims/приоритеты VRAM, envelope fail-closed, e2e origin-guard 403/200); регрессии test_engine/test_ai02/test_router_*/test_audit_lane10 зелёные.

## LANE19-QUOTA-AUDIT (draft, issue #144) — 29.11.2026 — §8.6 R-090 / QUOTA-01 → DONE (ветка `vibe/lane19-quota-audit-r090-df2011`)
- **R-090 · QUOTA-01 — аудит лимитов/ошибок провайдеров (429/401/402/quota/rate-limit)**: `core/router/quota.py` — `classify_response()` (единый разбор recorded HTTP-ответа: status + body + headers Retry-After / x-ratelimit-*; класс `quota_exhausted|auth_failed|rate_limited|server_error|unknown`; fail-closed: unknown ≠ quota), `record_error()`/`error_audit()` (daily/weekly счётчики, окна UTC day / ISO week, источник source, state `providers.<pid>.audit` в `data/router/quota.json`, envelope §8.1; `remaining()` → поле `audit`); OBS `router.quota.error`.
- **REST** `api/routes_providers.py`: `GET /api/providers/quota-audit`, `GET /api/providers/quota-audit/{provider}`, `POST /api/providers/quota-audit/record` (mutating — origin-guard SEC-01, без Origin → 403); `/api/providers/profiles` несёт `quota_audit`; `POST /api/providers/ping` пишет recorded не-200 (source=ping, fail-soft, без новых внешних вызовов).
- **UI**: ProvidersTab LocalCorePanel — badges QUOTA/RATE-LIMIT/AUTH/5XX/ERR на провайдерах + маркер `R-090 QUOTA-AUDIT`; `src/types/index.ts` (`QuotaErrorClass`, `ProviderQuotaAudit`, …).
- **Файлы**: `core/router/quota.py`, `core/providers_profile.py`, `api/routes_providers.py`, `src/components/tabs/ProvidersTab.tsx`, `src/types/index.ts`, `tests/test_quota_audit.py` (новый) + `tests/test_router_quota.py` (ключ `audit`, no-secrets), `docs/AUDIT_PROVIDERS.md` §7, `docs/ROUTER.md` §11, `docs/ROADMAP_CONSOLIDATED.md` (§8.6 R-090 → DONE + §13 LANE19-QUOTA-AUDIT).
- **Секреты**: не хранятся/не логируются (raw headers не пишутся, detail redacted SEC-02). Failover/triggers (lane20) не тронуты — переключение по-прежнему только quota 429 (ADR-12 §12.1).
- **Версия НЕ повышена** (релиз v3.19.26 — после merge, владелец релиза). **Проверка**: `python -m pytest tests -q` — 1190 passed, 1 skipped; `npm run typecheck`, `npm run build`, `npm run test:frontend` — чисто.
### Lane20 FALLBACK-CHAIN — issue #145, ветка `vibe/lane20-fallback-chain-r091-df2011` (draft PR)
- **R-091 · FAIL-02 (OPEN→DONE)** — авто-цепочка fallback local (Ollama/LM Studio/BIONIC/STRATA) → cloud-A → cloud-B в `core/router/failover.py` + `core/router/triggers.py`: триггер quota 429 на любом hop (ADR-12 §12.1) + local-hop `local_unavailable` (health) / `timeout` (opt-in политикой `local_switch_triggers`, дефолт — строгий 429-only); ADR-09 `allow_cloud=false` — cloud вне цепочки (приоритет task → data/router/config.json → settings.json); health pre-check локальных hop (`health_check`, fail-open, SSRF-guard `validate_url`); политика `chain_order`/`max_hops`/`cooldown_sec` (whitelist `save_config`); каждый hop — OBS-01 события `router.failover.*` + journal (`skip_health`/`switch`/`no_switch`) + счётчики `router.local_switches`/`router.health.skipped` с correlation_id; explain/status показывают политику (allow_cloud, local/all switch triggers, chain_order, health_check).
- **Файлы**: `core/router/failover.py`, `core/router/triggers.py`, `docs/FAILOVER.md` (секция R-091), `tests/test_failover_chain.py` (+12) + `tests/test_failover_triggers.py` (+7, старые кейсы не тронуты), `docs/ROADMAP_CONSOLIDATED.md` (§8.6 R-091 → DONE + §13 LANE20-FALLBACK-CHAIN).
- **Версия НЕ повышена** (запрещена задачей lane20 — релиз после merge, владелец).
- **Проверка**: `pytest tests/test_failover* tests/test_router_* -q` — зелено; `npm run typecheck`, `npm run build` — чисто.
### Lane22 SCREEN-UIA2 — issue #147, ветка `vibe/lane22-uia-actions-r087-df2011` (draft PR)
- **R-087 · SCR-03 (UIA-02) (OPEN→DONE)** — UIA-first действия по элементу (клик/двойной клик/ввод текста/hotkeys) — новый `core/screen/uia_actions.py`: резолв vision-index (R-086) → UIA element (Name/AutomationId) → Invoke/Value pattern, vision-fallback (bbox_abs → координаты), если UIA недоступен; capabilities `screen.uia.click/double_click/type/hotkey` = WRITE/confirm через Capability Gateway (single-use token, autonomous → off), dry-run (`params.dry_run` — план без ввода), rate limit (min_interval_sec + max_per_minute/60с), abort fail-safe; безопасность: password-поле → `allow_password_field`, системный диалог (#32770) → `allow_system_dialog`; ввод текста в журнал не пишется (text_chars), SEC-02.
- **Файлы**: новые `core/screen/uia_actions.py`, `tests/test_screen_uia_actions.py` (31 тест, моки без моделей/экрана), `src/components/tabs/ScreenUiaActionsPanel.tsx`; расширены `core/screen/index.py` (+`uia_needles`/`resolve`), `api/routes_screen_auto.py` (read-only `GET /api/screen-auto/uia/actions`; mutating origin-guard `POST /api/screen-auto/uia/resolve` dry-run, `POST /api/screen-auto/uia/action` — Gateway; `abort` также UIA), `src/components/tabs/ScreenTab.tsx`, `src/types/index.ts`, `docs/SCREEN_AUTOMATION.md` §10, `docs/ROADMAP_CONSOLIDATED.md` (§8.5 R-087 → DONE + §13 LANE22-SCREEN-UIA2).
- **Версия НЕ повышена** (запрещенная зона lane22; релиз после merge lane22, владелец). **Проверка**: `pytest tests -q` — 1196 passed, 3 skipped (screen-uia2: 31), `npm run typecheck` + `npm run build` + `npm run test:frontend` — чисто.

### Lane24 VOICE-INTENT — issue #154, ветка `vibe/lane24-voice-intent-r082-df2011` (draft PR)
- **R-082 · VOICE-03 (OPEN→DONE)** — intent-слой: вход (текст из STT или набранный) → `core/voice/intent.py` `IntentParser.parse()` → структурированное намерение `{intent, entities, confidence, capability, params}` → `run()` → вызов через Capability Gateway (R-018, `engine.execute_capability`; WRITE/CRITICAL → `confirmation_required` single-use token, как R-087). Каталог `INTENTS`: intent → capability (`repos.*`, `agent.context.read`, `screen.uia.*`, `providers.status`, `models.list`); парсинг — локальная модель из registry по task=chat (`router.matrix.lookup({'kind':'chat','allow_cloud': False})` → `engine.run_task(mode='fast')`), облако только opt-in (ADR-09); fast-path: явный capability ID в тексте + keyword-rules при недоступном LLM. Fail-closed: unknown intent → `clarify` (уточняющий вопрос) без действия; capability вне registry Gateway → блокировка; entities sanitized и фильтруются через whitelist `PARAM_KEYS` → params (Gateway валидирует по schema). Каждый intent — OBS-01 (`voice.intent.*` + emit с correlation_id) и journal kind=`intent`/`intent_run`.
- **Файлы**: новые `core/voice/intent.py`, `tests/test_voice_intent.py` (24); расширены `core/voice/__init__.py` (экспорт), `api/routes_voice.py` (`POST /api/voice/intent/parse` read-only dry-run + `POST /api/voice/intent/run` mutating с origin-guard require_origin и confirm для WRITE), `src/types/index.ts` (`VoiceIntentParsed/ParseResponse/RunResponse`), `docs/VOICE.md` (секция intent), `docs/ROADMAP_CONSOLIDATED.md` (§8.4 R-082 → DONE + §13 LANE24-VOICE-INTENT).
- **Версия НЕ повышена** (запрещена lane24; релиз после merge — владелец). **Проверка**: `python -m pytest tests -q` — 1314 passed, 3 skipped (lane24: 24), `npm run typecheck` + `npm run build` + `npm run test:frontend` — чисто.
### Lane30 CONTEXT — issue #160, ветка `vibe/lane30-context-r113-df2011` (draft PR)
- **R-113 · CTX-01 (PLANNED→DONE)** — кураторский контекст: в промпт только нужные файлы/доки. Новый `core/context.py` (профили `minimal`/`roadmap-work`(default)/`debug`/`voice`; скоринг по query; лимит max_tokens clamp 512..32768; усечение по приоритету продуктовые доки → код → остальное; RAG-hook под R-115 — только подбор файлов, `set_ranker`/lazy `core.rag`), новый `api/routes_context.py` (+1 строка в `api/__init__.py` ALL_ROUTERS, append; read-only `GET /api/context(/profiles|/current|/preview|/build)`, mutating `POST /api/context/profile` под origin-guard SEC-01; allowlist чтения: safe_path, без `data/`/secrets/критичных конфигов, symlink/reparse пропускаем), `src/types/index.ts` (append), `tests/test_context_profiles.py` (18), `docs/CONTEXT.md`; `agent_engine.py` НЕ трогаем — слой поверх, интеграция только через публичные read-функции `core.context.build_context/preview`. ROADMAP §9.1 R-113 → DONE + §13 LANE30-CONTEXT.
- **Версия НЕ повышена** (запрещена задачей lane30 — релиз после merge волны 6, владелец). **Проверка**: `pytest tests/test_context_profiles.py -q` (18 passed) + полный `pytest tests -q`, `npm run typecheck`, `npm run build`, `npm run test:frontend` — зелёные.
### Lane33 DOCTOR+E2E — issue #163, ветка `vibe/lane33-doctor-e2e-r127-r131-df2011` (draft PR)
- **R-127 · OPS-01 (BACKLOG→DONE)** — doctor-диагностика: новый `core/doctor.py` (строго read-only: python/node/git/ollama, порты 8080/5173, права на запись в data/ через os.access, размер dist/, диск, git-ветка, deps, версия; у каждой проверки status ok/warn/error + detail + recommendation, итог overall + counts, бюджет ≤15 мин — таймауты subprocess ≤5 с/HTTP ≤2 с/socket ≤0.5 с, реально секунды) + read-only REST `GET /api/doctor` (новый `api/routes_doctor.py`, регистрация в `api/__init__.py` ALL_ROUTERS; кэш 5 с, Cache-Control no-store, OBS-01 событие `api.doctor`) + CLI `python -m core.doctor [--base DIR] [--json]`; без mutating-действий.
- **R-131 · E2E-01 (BACKLOG→DONE)** — набор 20 типовых e2e-задач: новый `tests/test_e2e_typical_tasks.py` — end-to-end через REST без моков (FastAPI-app в fixture без nicegui, тот же wiring что в main.py, TestClient + loopback-shim): version/status/doctor, docs/list + md read (корень и docs/), patches list/stats/progress, plugins list/catalog/diagnostics/health, repos.status + repos.diagnostics на fake-git-репо (install/enable/exec с валидным loopback-Origin; без Origin mutating → 403), screen status, screen-auto status, updates state/overview, agents capabilities, security audit + obs metrics; метрика успеха ≥90% (18/20) — считается в test_e2e_metric_ge_90pct, skip там где нужен пакет ollama или git-бинарник.
- **Файлы**: новые `core/doctor.py`, `api/routes_doctor.py`, `tests/test_doctor.py` (11), `tests/test_e2e_typical_tasks.py` (20 задач + метрика); append `api/__init__.py` (+doctor_router), `src/types/index.ts` (DoctorStatus/DoctorCheck/DoctorReport), `docs/OPERATIONS.md` §7 (doctor), `docs/ROADMAP_CONSOLIDATED.md` (§9.2 R-127/R-131 → DONE + §13 LANE33-DOCTOR-E2E).
- **Версия НЕ повышена** (владелец релиза — merge волны). **Проверка**: `pytest tests/test_doctor.py tests/test_e2e_typical_tasks.py tests/test_e2e_api.py -q` — зелёные локально без ollama/nicegui (агентные caps — skipif без пакета ollama); `npm run typecheck` + `npm run build` + `npm run test:frontend` — чисто; CI зелёный (в CI все модули есть — e2e выполняется полностью).

### Lane39 AUDIT+HARDENING — 29.11.2026 — ветка `vibe/audit-hardening-044417` (draft PR) — версия НЕ повышена (владелец релиза)
- **LINT-01 (новый gate)**: `tests/test_lint_gate.py` — pyflakes по всем runtime-*.py; исключения: `__init__.py` (re-export), строки с `# noqa` (lazy-probe импорты), relative `from . import X`. `pyflakes>=3.2.0` в `requirements-dev.txt`; CI jobs `engine` и `integration` ставят pyflakes.
- **Dead-code cleanup**: удалены неиспользуемые импорты/локалы (agent_engine.py, api/routes_patches.py, api/routes_project.py, api/routes_providers.py, api/shared.py, core/memory, core/models/{manager,vram_advisor}, core/plugins/{api,confirmations,loader,permissions,registry}, core/providers_profile.py, core/router/{matrix,triggers}, core/sandbox/{__init__,windows}, core/screen/{gate,uia_actions}, core/vibe/{loop,orchestrator}, core/voice/store.py, main.py, setup_rollback.py, launcher_supervisor.py); side-effect-вызовы сохранены как bare-calls (`matrix._upsert_model`, `orchestrator._call_router`).
- **Docs drift**: шапки версий README.md, docs/ARCHITECTURE.md, docs/USER_GUIDE.md: 3.19.27→3.19.30 (единый источник `version.py`), PR-диапазон #10–#185.
- **Аудит-результат**: TODO/FIXME — чисто; захардкоженные секреты — не найдены; compileall — ок; baseline 1510 passed / 3 skipped; после правок pyflakes-gate чист; frontend test:frontend/typecheck/build green.
- docs(roadmap): §9.2 отмечен полностью закрытым на v4.0.0 (PR #195); остаток — архив §9.3 (R-148..R-161) + §12 вопросы.

- Решения владельца (30.11.2026): §12.3 п.1 — `GET /api/providers/availability` (cloud провайдеры/ключи bool + квоты, ключи не раскрываются; local_engines + llamacpp modes); п.2 — голосовой интерфейс только RU (`language` = `ru` в store и /api/voice/transcribe|turn); §12.5 R-073 — llama.cpp: внешний llama-server (lane32) + embedded-проба llama-cpp-python. Тесты: `tests/test_owner_decisions.py` (4). PR #186 (lint-гейт) смержен в main.
### Lane UI-SHELL — 30.11.2026 — ветка `vibe/ui-shell-variant-d-appearance-c8d0a0` (appearance-only: Бар B rail 56↔240, шапка 32px, подвал 72px, i18n RU/EN, темы/блоки, Updates variant 3, 10s version poll + toast)
- **Shell**: `SideRail.tsx` (группы emerald/sky/fuchsia, RU-названия + tooltip, бейджи, gear→SettingsModal), `Header.tsx` 32px (логотип, таб, кластер дисков, bell, чип версии, кнопка обновления), `Footer.tsx` 72px (метрики+спарклайны+min/max; статус: сервисы/модель/событие/аптайм/язык), `useSystemResources` (единый poller)
- **Prefs/i18n**: `src/utils/prefs.ts` (language/theme/view/blocks/railCollapsed, localStorage), `src/i18n.ts` (RU default / EN), темы в `index.css` (data-theme/data-view)
- **Updates variant 3**: KPI с датами МСК (`versions().dates`), шаги с elapsed/ETA (`stepTimings`), единый журнал (`UpdateJournalPanel` + patchLog), убраны строки про PATCHMASTER/ручной мастер/fetch; `useVersionWatch` — poll `/api/updates/versions` каждые 10 с, один toast на новую версию GitHub, без автоприменения
- **Backend (read-only, additive)**: `core/updater/manager.py` `_ref_commit_date` + `versions().dates`; `api/routes_system.py` `/api/system/resources` +`cpu_percent`/`disks`/`net`/`uptime_seconds` (stdlib-only)
- **Tests**: `tests/test_ui_shell_resources.py` (4), `test_update_versions.py` (+dates), `tests/update_presentation.test.mjs` (+formatMsk/formatDurationSec/stepTimings), nav UI-тесты → SideRail; full pytest 1541 passed, tsc+build+test:frontend green
- **UI-SHELL fix (PR #214 review)**: убран subtitle «Автопроверка GitHub…»; кнопка входящей синхронизации возвращена в шапку сразу после чипа версии; рельс — плотнее пункты (h-8, space-y-0) + полосы-разделители между группами; подвал — крупнее шрифт, убран min/max, спарклайны 64x21, рестарт перенесён в правый угол; CPU метрика — fallback getloadavg на POSIX
- **UI-UPDATES-D2C (ветка `vibe/updates-tab-d2c-c8d0a0`, без PR)**: Updates-tab D2-c (группы бэк/фронт/дизайн/шаги слева, журнал справа, полоса отсчёта 10 с, ручное применение); netstat -e parse fix (EN/RU); Updates-маркер убран из подвала; checkCountdown + тесты
- **UI-FOOTER-METRICS-FIX** (30.11.2026 — ветка `vibe/footer-metrics-fix-c8d0a0`, без PR): фикс счетчиков CPU/Сеть в подвале — win32 CPU: `wmic cpu get loadpercentage` первым, затем CIM (timeout 6s); win32 `netstat -e`: парсинг колонок по 2+ пробелам (Bytes-группы вида "1 234 567" склеиваются, ранее recv=1/sent=234) + fallback-строка Байты; фронт `useSystemResources`: carry-forward последних ненулевых cpu/netMbps; `Footer.tsx`: диск убран из метрик подвала (остается DiskCluster в шапке), CPU из истории; тесты `test_netstat_bytes_row_fallback` + `test_cpu_wmic_parse` (8/8 green); tsc/build/test:frontend green
- **UI-NET-ENCODING-FIX** (30.11.2026 — ветка `vibe/footer-net-encoding-fix-c8d0a0`, без PR): фикс счетчика Сеть в подвале на RU Windows — win32-subprocess больше не используют `text=True`; новый `_decode_console_bytes` (UTF-16 для wmic, cp866/cp1251 для netstat/powershell) + байтовый capture во всех 6 вызовах `api/routes_system.py`; регрессионные тесты с реальными байтами cp866/UTF-16 (+3, всего 11/11 green)
- **CI-FLAKY-FIX** (30.11.2026 — ветка `vibe/fix-flaky-model-manager-test-c8d0a0`): починен flaky `test_unknown_schema_fail_closed_no_overwrite` (падал на ubuntu-full CI run 46495860615) — убран фоновый download-поток из теста (гонка `_save` vs прямой перезаписи state-файла), теперь `m._save()`; 5/5 прогонов green
- **UI-AUTOCHECK-REFRESH** (30.11.2026 — ветка `vibe/updates-autocheck-refresh-c8d0a0`, без PR): автопроверка версий теперь реально опрашивает GitHub — GET /api/updates/versions → `versions(refresh_remote=True)` → throttled `git ls-remote` + `fetch` только при сдвиге origin/main (busy-guard, never raises, офлайн → кэш); toast о новой версии и проверка при перезагрузке снова работают; тесты +4 (7/7 green)
- **UI-SHELL-APPROVED** (30.11.2026 — ветка `vibe/shell-mic-footer-c8d0a0`, без PR): подвал — динамическая высота по блокам + подложка сегментов метрик; шапка — широкий микроблок (белая/красная иконка, зелёный уровень, клик = полное выключение микрофона), зелёная кнопка с прогресс-дугой по собственной рамке (emerald, 10с), amber-пилюля с пилюльным контуром при обновлении; полоска Updates 2px; UI-gate тесты +5
- **UI-WIZARD-FIXES** (30.11.2026 — ветка `vibe/updates-wizard-fixes-c8d0a0`, без PR): мастер обновления больше не сбрасывает версии в «—» при недоступности бэкенда во время npm ci (carry-forward в useUpdateWizard); удалена горизонтальная полоса прогресса шага; чип «Дизайн · UI shell» зелёный; UI-gate +3
- **UI-UNPUSHED-PUSH** (30.11.2026 — ветка `vibe/unpushed-push-ui-c8d0a0`, без PR): тост о непушенных коммитах с кнопками «в main»/«Подробности», блок коммитов + push в мастере обновления (POST /api/updates/push-main, origin-guard, `push_main()`); Рестарт на 2px выше; микробейдж: guard/resume/ретрит
- **UI-MIC-FALLBACK** (30.11.2026 — ветка `vibe/mic-fix-c8d0a0`): MicBadge — каскадный getUserMedia: сначала «жёсткие» constraints (channelCount/echoCancellation/noiseSuppression), при OverconstrainedError/NotFoundError — plain `{ audio: true }`, затем перебор всех audioinput по `deviceId: { exact }`; NotAllowedError — сразу отказ; «микрофон не найден» — только если ни один вариант не открылся (USB-микрофон, отключённый в Windows, тоже подхватывается); UI-gate +1
- **UI-PR-MERGE** (30.11.2026 — ветка `vibe/pr-merge-ui-c8d0a0`): автоапдейтер видит открытые PR со статусом CI (gh → фолбэк GitHub API, кэш 120с) в `versions().open_prs`; тост «PR с пройденными тестами» с кнопками «Залить в main»/«Подробности»; в «Мастер обновления» — блок открытых PR (статус-чипы green/red/pending/none) и для green кнопка «Залить в main и обновить» → POST `/api/updates/merge-pr` (только green, чистое дерево, main, сверка head sha, merge --no-ff + push origin main) → далее стандартный incoming-apply; тесты +9 backend, +2 UI-gate
- **UI-MIC-SYSTEM-MUTE** (30.11.2026 — ветка `vibe/mic-system-mute-c8d0a0`): полное отключение микрофона вместо per-tab: общий mute по всем вкладкам (localStorage + BroadcastChannel, MicBadge + VoiceTab), плюс на Windows системное выключение устройства записи через PnP (`/api/system/mic-mute`, Disable/Enable-PnpDevice, loopback-guard, требуется admin); клик по бейджу глушит всё; тесты +9, UI-gate +1
- **UI-NO-TIMER-BAR** (30.11.2026 — ветка `vibe/fix-timer-mic-c8d0a0`): из «Мастер обновления» убран верхний горизонтальный бар таймера автопроверки (2px progressbar); остался текст «следующая через N с»; UI-гейты переведены на отсутствие полосы
- **UI-MIC-MUTE-ALL-DEVICES** (30.11.2026 — ветка `vibe/fix-timer-mic-c8d0a0`): системный mute теперь выключает/включает ВСЕ PnP-устройства записи (все классы, имя микрофон/microphone), а не первое в AudioEndpoint; `start()` не открывает микрофон при isMicMuted(); `track.onended` → stopAll/stopMic, т.е. выключение устройства в системе сразу глушит бейдж и Voice; тесты обновлены
- **UI-RESTART-ELEVATED** (30.11.2026 — ветка `vibe/restart-elevated-c8d0a0`): кнопка Рестарт на Windows без admin прав перезапускает всю панель через UAC (ShellExecuteW runas → launcher.bat --takeover): старый супервизор по restart-elevated.flag останавливает детей и завершается, elevated-экземпляр ждёт порты и поднимает детей с admin (работает системный mute микрофона); отмена UAC → ошибка, панель не падает; уже admin → обычный рестарт; GET /api/system/elevation + тултип кнопки; тесты +9, UI-gate +1
- **UI-RESTART-ELEVATED-V2** (30.11.2026 — ветка `vibe/restart-elevated-c8d0a0`): UAC-релонч через PowerShell `Start-Process -Verb RunAs` как основной путь (отмена UAC → CANCELLED → 409 uac_cancelled), ShellExecuteW фолбэком с корректной проверкой SE_ERR_CANCELLED=1223 (>32, раньше считался успехом); при отказе рестарт-UI не зависает — красный бейдж с ошибкой; тултип микрофона показывает код ошибки PnP-mute; тесты +6, UI-gate +1
- **UI-PR-AREAS** (30.11.2026 — ветка `vibe/pr-areas-c8d0a0`): иконка 🔀 в блоке «Открытые PR» больше не битая (настоящий символ вместо \u-эскейпа в JSX-атрибуте); у каждого PR — даты created/updated и чипы областей влияния (бэк/фронт/дизайн/обновления/доки/merge-gate) по списку изменённых файлов + «обновлён … МСК»; тесты +2, UI-gate +1
- **UI-MIC-ADMIN-HINT** (30.11.2026 — ветка `vibe/mic-admin-hint-c8d0a0`): диагностика системного mute: `admin`+`devices[]` в ответах /api/system/mic-*, фильтр PnP шире (гарнитуры/headset), при ps_failed без admin — подсказка про Рестарт (UAC) прямо в ответе и в тултипе бейджа микрофона; тесты +1, UI-gate +1
- **CI-TEST-WIN-ADMIN** (01.12.2026 — ветка `vibe/fix-mic-test-win-c8d0a0`): тест-фикс после red CI v4.1.9 на windows-latest — `test_mic_power_state_parses_json` стаблит `_is_admin` (на windows-раннерах GitHub процесс admin, assert падал); тест теперь платформо-независим
- **UI-UPDATES-RESTART-ELEVATED** (01.12.2026 — `vibe/updates-restart-elevated-c8d0a0`): перезапуск после автообновления (POST /api/updates/restart) на win32 без admin теперь также идёт через UAC: новый core/win_elev.py (is_admin/ps_quote/elevated_relaunch: Start-Process -Verb RunAs + фолбэк ShellExecuteW runas, отмена UAC = 409 uac_cancelled без флагов), при успехе — restart-elevated.flag + takeover с правами admin; api/routes_system.py — обёртки _win_elev; тесты +4, UI-gate +1^M
- **UI-TAKEOVER-HARDENING** (01.12.2026 — `vibe/takeover-hardening-c8d0a0`): фикс падения окна UAC-рестарта после обновления: takeover.lock (O_EXCL+stale-pid) — loser-окно выходит 0 без bind-ошибок; stop() устойчив к ProcessLookupError; ELEVATED_FLAG проверяется до unlink; старт детей retry x3; win_elev: UAC timeout 120s → uac_timeout без фолбэка; request_restart//api/system/restart идемпотентно (флаг есть → без повтора); тесты +5, UI-gate +1^M

| 06.12.2026 | PR #338–#350 | панель мастера обновлений, дедупликация опросов/таймеры в настройках, автопересборка dist, pre-bind портов, svod правил LAUNCHER_RULES.md | merged |
| 06.12.2026 | PR #352 | пульт процессов (мастер обновлений) и таймеров (футер), тост «Сборка UI… N сек», npm-кэш node_modules по sha256(lock), dev file-watcher (--dev), ui_build.json от launcher/watchdog | draft |
