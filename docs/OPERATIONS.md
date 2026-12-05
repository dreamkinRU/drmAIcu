# OPERATIONS — эксплуатация на реальной Windows-машине (MEGA)

Документ для ручных операций на боевой машине (проект в облачной папке Mega). Для AI-агентов сначала читать `docs/HANDOFF.md` (ADR-05 — правила передачи дел), актуальный план — `docs/ROADMAP_CONSOLIDATED.md`.

## 1. Целевая машина и путь установки

- Проект живёт в облачной папке Mega: `G:\Mega\git\drmAIcu` (буква диска Mega может отличаться; главное — путь внутри синхронизируемой папки).
- После синка Mega возможен `dubious ownership`: `git config --global --add safe.directory G:/Mega/git`.
- Python 3.12 + Node.js 22 в PATH; зависимости: `pip install -r requirements.txt`, затем `npm ci` и `npm run build` (при первом запуске это сделает сам `launcher.bat`).
- `data/` — в исключениях облака Mega (локальные состояния не синхронизируются).

## 2. Запуск (launcher)

- Основной запуск: `launcher.bat` — watchdog (Python Core на :8080 + Vite dev на :5173 + браузер). Окно launcher должно оставаться открытым, пока работаете.
- Только бэкенд: `python main.py`. Версия UI берётся из `GET /api/version` (единый источник — `version.py`).
- Строки `[watchdog HH:MM:SS]` в окне launcher — тайминг рестарта: `started Core/UI (attempt 1/3)`, `Core/UI ready in X.Xs {'8080': True, '5173': True}`, `restart requested by flag`, `Core/UI stopped in X.Xs`. Строка `still starting Ns` повторяется каждые 5 s, поэтому медленный старт (антивирус, MEGA) виден и не считается падением: повторный запуск бывает только после реального выхода процесса, а потолок `hang` = 90 s расходуется один раз.

## 3. Smoke-проверка машины (OPS-01, R-030)

- Скрипт: `scripts/smoke_windows.ps1` (ASCII-only, без BOM; пути с `$` — в одинарных кавычках; git вызывается только через `& git $args`).
- Dry-режим (по умолчанию, ничего не меняет): `pwsh -NoProfile -File scripts\smoke_windows.ps1`
- Свой путь: `pwsh -NoProfile -File scripts\smoke_windows.ps1 -RepoPath 'G:\Mega\git\drmAIcu'`
- Применить обновление (только когда машина IDLE, см. §4): `pwsh -NoProfile -File scripts\smoke_windows.ps1 -Apply`
- CI проверяет скрипт только парсингом (`Parser::ParseFile` + проверка ASCII/no-BOM) и никогда его не запускает — job `OPS-01 smoke script parse (no run)` в `.github/workflows/ci.yml` (проверяет все `scripts/*.ps1`).

### 3.1 Разблокировка Update Manager (`scripts/unblock_updater.ps1`)

- Когда journal (`data/updater/journal.json`) застрял в `RESTART_REQUIRED` с мертвым PID, а порты :8080/:5173 заняты старыми процессами: `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\unblock_updater.ps1` (`-DryRun` — только диагностика; `-Yes` — без prompt; `-NoIncoming`/`-NoBuild` — пропустить update/build; `-NoFetch` — не ходить в сеть за fetch, считать по кэшированному `origin/main`). Шаги: диагностика (сначала локальные проверки в доли секунды — HEAD, изменения, journal, PID на :8080/:5173; fetch — только при отсутствии `-DryRun`/`-NoFetch`, это единственный медленный шаг) → остановка только своих процессов (проверка CommandLine/имени процесса через `Win32_Process`; если cmdline недоступен — fallback по имени python/node на портах :8080/:5173; чужие PID не трогает, в WARN печатает name/cmd) → journal в `data\updater\backup\journal-<ts>.json` → ff-only merge и `npm run build` при необходимости → запуск `launcher.bat` и ожидание готовности → `POST /api/updates/incoming` и polling `GET /api/updates/state` с `POST /api/updates/restart` при `RESTART_REQUIRED`. Лог: `logs\unblock-<ts>.log` — в каждой строке прошедшее время с начала скрипта `[+N.Ns]`, команды дольше 1 с помечаются `SLOW <cmd> took Ns`, ход диагностики — маркерами `diag: ...`. ASCII-only, без BOM; git только через `& git $args`; результаты команд логируются только как скаляры (`code=`/`out=` через `Format-Run`), чтобы исключить рекурсию при форматировании.

## 4. Обновление (update) — только в IDLE

- IDLE = нет запущенной операции обновления (журнал `data/updater/journal.json` не в состоянии `APPLYING`/`PREPARING`/`RESTORING`/`RESTART_REQUIRED`/`RECOVERY_REQUIRED`, нет файла `restart.flag`) и закрыты редакторы/IDE над файлами проекта.
- Mega: на время git-операций и `npm ci`/`npm run build` синхронизацию Mega лучше приостановить (иначе WinError 5 / занятые файлы — см. `docs/HANDOFF.md` §7).
- Порядок: smoke в dry-режиме → обновление через `sync.bat` или UI (Repos → Sync; Update Manager: check → incoming → apply) → если после pull изменился `package-lock.json`, выполнить `npm install` → обязательно `npm run build` после обновления → рестарт.
- Рестарт: закрыть окно `launcher.bat` и запустить его снова (watchdog поднимет Core + фронт). После рестарта проверьте версию в шапке UI (`GET /api/version`).

## 5. Чек-лист ручной проверки после обновления

- `GET /api/version` отдаёт ожидаемую версию; `GET /api/updates/overview` — read-only (без process lock), отвечает 200.
- `GET /api/status`, `GET /api/agents/capabilities`, `GET /api/security/audit` отвечают 200.
- Mutating API без заголовка Origin → 403 (`origin_required`); с `Origin: http://localhost:5173` — guard проходит.
- Логи: `GET /api/logs` (audit-записи mutating-вызовов, секреты замаскированы redaction).

## 6. Откат (rollback)

- Порядок отката и диагностика — `docs/UPDATE_MANAGER.md`; страница отката — `rollback.html` (`GET /rollback`).
- Бэкапы патчей — `backups/`, архив — `patch/archive/`, журнал PATCHMASTER — `patch_journal.json` (crash-recovery выполняется при старте `main.py`).

## 7. Doctor — диагностика окружения (R-127, lane33)

- `GET /api/doctor` — строго read-only отчёт (GET, без Origin; `Cache-Control: no-store`, кэш отчёта 5 с). Проверки: python, node, git, ollama (бинарник + HTTP `GET /api/tags`), порты 8080/5173, права на запись в `data/` (через `os.access`, без создания файлов), размер `dist/`, свободное место на диске, git-ветка проекта, зависимости (fastapi/requests), версия приложения (`version.py`). У каждой проверки — `status` ok/warn/error + `detail` + `recommendation`; итог — `overall` + `counts`.
- CLI: `python -m core.doctor [--base DIR] [--json]` (exit 0 при overall ok/warn, 1 при error). Без mutating-действий: только чтение (os.stat/os.access/listdir/walk, socket connect, HTTP GET, `--version`).
- Цель R-127: на чистой машине первый ответ ≤15 мин — весь doctor ограничен таймаутами (subprocess ≤5 с, HTTP ≤2 с, socket ≤0.5 с; бюджет `time_budget_ms` = 15 мин в отчёте), реально выполняется за секунды (`duration_ms`).
- При `error`/`warn` следуйте `recommendation` соответствующей проверки (например: нет прав на запись в `data/` — выдайте права/снимите блокировку Mega; нет `dist/` — `npm ci && npm run build`, launcher сделает сам; порт 8080 закрыт — запустите `launcher.bat`).
