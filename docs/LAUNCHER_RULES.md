# LAUNCHER_RULES — свод правил процессов запуска drmAIcu

Владелец правил: владелец репозитория (dreamkinRU). Изменения — только через PR с описанием «что и зачем».

## 1. Процессы и порты

| Процесс | Файл | Порт | Роль |
|---|---|---|---|
| watchdog (launcher) | `launcher.bat` → `launcher_supervisor.py` | — | держит детей, рестарт по `restart.flag`, открывает браузер |
| backend (Core) | `main.py` | **8080** | API, NiceGUI |
| frontend (UI) | `frontend_server.py` | **5173** | статика dist/ + vite |

Правило: порты pre-bind'ятся до спавна детей (PR #350), чтобы занятый порт давал понятную ошибку сразу, а не proactor AssertionError.

## 2. Старт (launcher.bat → watchdog → дети)

1. Проверка `python`/`node` в PATH.
2. Сборка фронта **только если dist старше src** (stale по mtime; PR #339). npm-кэш: `node_modules` кэшируется по `sha256(package-lock.json)` (junction), `npm ci` только при смене lockfile.
3. `mkdir patch logs`.
4. Старт `launcher_supervisor.py`.
5. Pre-bind/probe портов; при `--takeover` — до 90с на освобождение портов.
6. При рестарте по `restart.flag`: если dist старше src — `npm run build` (PR #342), затем спавн детей.
7. Ожидание ready обоих портов (poll 0.25с, прогресс каждые 5с, HANG_TIMEOUT 90с, попыток 3).
8. `webbrowser.open('http://127.0.0.1:5173')`.

**Метрика «старт завершён»** = оба порта ready (`Core/UI ready in X s` в логе watchdog).

## 3. Автопересборка UI (без ручных действий)

- Prod: пересборка при старте/рестарте, если dist старше src (#339/#342). File-watcher в prod НЕ держим; триггер на событие обновления (git pull / merge PR).
- Dev (`launcher.bat --dev` → watchdog спавнит `scripts/dev-watch.mjs`): stdlib `fs.watch` (recursive) + `vite build` с debounce 500мс; без новых зависимостей (chokidar нет в lock).
- Во время сборки — тост вверху справа «Сборка UI… N сек» (тик 1с), после завершения остаётся 5с с итогом.

## 4. Пульт процессов и таймеров в UI

- Таймеры: строка в футере — имя, интервал, последний/следующий опрос, длительность, пауза (hidden/неактивная вкладка); изменение — выпадашкой прямо из футера.
- Процессы: в мастере обновлений — pid, имя, аптайм, порт, CPU/RAM (psutil).
- Бэкенд: расширение `/api/system/resources` (процессы + активные таймеры).

## 5. Опросы (polling)

- Единый источник версий: один опрос `/api/updates/versions` (5с активная вкладка «Обновления» / 30с в фоне; шапка не дублирует).
- Overview — только по событию (открытие вкладки + после операций).
- Пауза всех опросов при `document.hidden`; хуки опрашивают только свою активную вкладку.
- Все интервалы — в Настройки → Таймеры.

## 6. Правило изменений

Никаких изменений существующих деталей «на лету» без PR. Каждый PR фиксируется в `docs/CHANGELOG.md`:
`| дата время | PR #n | что и зачем | статус |`.
ROADMAP (`docs/ROADMAP_CONSOLIDATED.md`) — append-only, только план; история — в CHANGELOG.

## 7. Правила после мерджа PR (ветки)

- Сразу после merge PR ветка удаляется (кнопка «удалить ветку» в блоке «PR на ветках» мастера обновлений или `git push origin --delete <branch>`).
- Коммиты пушим ТОЛЬКО в ветку открытого PR. Пуш в ветку уже смерженного PR = коммит «теряется» с панели (инцидент #352) — блок «PR на ветках» подсвечивает такие ветки (статус merged, ahead > 0).

## 8. Чеклист старта на Windows (root-cause, инциденты #350/#351/#355)

1. Pre-bind портов 8080/5173 до старта — занятый порт = понятный SystemExit(2), не proactor AssertionError.
2. Guard от in-process re-exec NiceGUI 404-handler (main.py).
3. takeover.lock (O_EXCL + stale-pid) при --takeover.
4. stale-пересборка dist по дате HEAD-коммита (единая семантика с менеджером).
5. dev-watcher и прочие спавны — только с явными аргументами (NameError в _start_children_with_retry, #355).

## 9. Read-path и lock

- Read/опрос-эндпоинты (versions, overview, state, resources, logs) НЕ берут process lock — иначе UI ждёт долгую операцию обновления (#341).
- У «лёгких» эндпоинтов — кэш с TTL (merged_prs 30с, branches 30с, resources 2.5с), чтобы poll не бил в git/GitHub на каждый запрос (#334).

## 10. Что делать при падении (до инцидента)

- Панель мастера → блок «Процессы» → кнопка «Диагностика» (запускает `scripts/diagnose-processes.ps1`, #353) — one-shot снимок процессов/портов.
- Порт занят чужим процессом: watchdog убивает только свои (по cmdline репо), чужие — НЕ трогает; см. `netstat -ano`.
- Рестарт не применился: баннер RESTART_REQUIRED в мастере; на Windows без admin — UAC-окно launcher.
