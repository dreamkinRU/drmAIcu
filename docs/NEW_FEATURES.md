# Новые возможности drmAIcu

**Версия 4.1.170 Vision** · Обновлено: 03.12.2026 · PR #10–#282 и патчи 144–176

Ниже сохранена историческая хронология возможностей. Тестовый результат 88 passed относится к старому состоянию v3.6.1; текущий результат проверяется в GitHub Actions для конкретного коммита и не фиксируется здесь.

## 4.1.x (30.11–01.12.2026, PR #207–#261) — волна 9 (R-171..R-180) + UI/безопасность
- **Волна 9 закрыта (R-171..R-180, PR #207–#218)**: Quota Ledger (SQLite, `/api/quota/*`), профили роутера private/balanced/vibe_coding с hot-reload, task-bench (20 file-based задач, цель ≥90% локально), e2e-regression pack в CI, doc-drift gate (R-175), стабилизация screen (UIA-first), RU-bench голоса (WER ≤ 6%, p95 TTS ≤ 800 ms), memory-persona, единая obs-панель, reaudit-gate (test_dod_audit).
- **UI shell**: MicBadge в шапке (privacy off, полный клик = выключение микрофона), зелёная sync-дуга, amber-пилюля при ручном обновлении, footer с метриками (версия/хеш, CPU/сеть), полоса Updates 2px.
- **Update Manager в UI**: автопроверка версий (poller 10s → throttled ls-remote/fetch, offline → кэш), список открытых PR с CI-статусами и области изменений, merge green-PR в main, обнаружение неотправленных коммитов + «↑ в main» / «Подтвердить», перезапуск с правами администратора через UAC (кнопка + POST /api/updates/restart, uac_cancelled без паники).
- **Микрофон**: каскадный fallback getUserMedia, app-wide mute между вкладками (localStorage + BroadcastChannel), системный mute всех PnP-устройств + HKCU ConsentStore (работает и без admin), подсказка «нужен admin — Рестарт (UAC)».
- **UAC/takeover hardening**: takeover.lock (O_EXCL + stale-pid), loser-процесс выходит с кодом 0, очистка stale restart-elevated.flag, uac_timeout 120s, reaping «осиротевших» супервизоров на портах 8080/5173.
- **Безопасность**: merge_gate v3 (owner-approve + green checks + single-use OTP, секреты в приватном репо drmaicu-gate-state), CODEOWNERS + rulesets, очистка публичных репо организации.
- **В работе**: Marketplace v2 (R-181, волна 10, draft PR) — установка пакетов через review_token, rollback, витрина marketplace.html. **Осталось**: R-183 cloud-quota failover (issue #231).

## 4.0.x Vision (29–30.11.2026, PR #164–#195) — Vision 4.x complete
- **Local-first доведён до конца**: единый Inference Router (R-096) + политики `data/router/policy.json` (R-118) + llama.cpp external/embedded (R-073) + Local Model Manager/bench/VRAM-advisor (R-095/R-097/R-098); облако — только opt-in fallback (ADR-09/ADR-16); `GET /api/providers/availability` (v4.0.1, ключи как bool).
- **Локальный RU-only голос**: ASR faster-whisper + TTS Piper (R-107/R-108), intent (R-082), dialog/barge-in/wake word (R-084), `language=ru` clamp (v4.0.1); cloud TTS — opt-in.
- **Computer Use**: UIA-first (R-087), guardrails (R-088), READ-контекст экрана (R-089), доменный статус (R-125/R-135).
- **Vibe**: self-check в git-worktree песочнице (R-092), pipeline вариантов → judge (R-111), пресеты (R-122), автономные сценарии + kill-switch (R-126/R-136).
- **Память и RAG**: `/api/memory/*` (R-119), контекст (R-113), RAG по `docs/` (R-115); алерты по метрикам obs (R-123).
- **Безопасность**: deny-by-default для unknown permissions (R-147), DoD-аудит (`docs/DOD_AUDIT.md`, R-137..R-146), pyflakes-gate в CI (LINT-01, PR #186).
- **Тесты**: 1537 collected на v4.0.1 (1534 passed, 3 skipped); full suite на v4.1.3 — 1699 passed, 1 skipped; далее прирост в v4.1.4–v4.1.13, CI green (pytest ubuntu+windows + typecheck/build/test:frontend).

## 3.18.0 Model (Update Manager)

Межпроцессная блокировка, диагностика файловых отказов, защита журнала и проверка версии/HEAD после рестарта; аварийные тесты Git и блокировок.

## 3.17.0 Model (27.11.2026, консолидация PR #54 и PR #59)

### Architecture hardening: PATCHMASTER, Repos Sync, Plugin API и Worker Runtime
- TypeScript/JavaScript validation теперь fail-closed: PASS только после успешного запуска validator; отсутствие Node.js/скрипта, timeout и launch error возвращают UNAVAILABLE и блокируют запись.
- Повреждённый crash journal и orphan journal.tmp блокируют новые apply/rollback и сохраняются для диагностики; multi-file transaction документирована как crash-recoverable, но не atomic visibility для внешних читателей.
- Repos Sync сериализован под advisory lock всего flow; staged tree сверяется перед commit и после commit; при mismatch push запрещён. Git output проходит credential redaction.
- Plugin API проверяет browser Origin/Sec-Fetch-Site и loopback Host для mutating-запросов; это CSRF/DNS-rebinding mitigation, не user authentication.
- PluginResourceGovernor ограничивает до 8 worker-процессов и 16 одновременных RPC; worker lifecycle и завершение process tree усилены. Hard CPU/RAM quotas и полноценная OS sandbox остаются вне этого изменения.
- Добавлены регрессионные тесты на corrupt journal, unavailable validator, API origin guard, resource limits, Git secret redaction и staged-tree race.

## 3.6.1 Model (23.11.2026, патчи 144–160)

### Новые локальные провайдеры и единая вкладка «Провайдеры»
- **Подключение локальных серверов**: добавлены провайдеры **Strata** (`http://127.0.0.1:47831/v1`), **LM Studio** (`http://localhost:1234/v1`) и **Bionic AI** (`http://localhost:1235/v1`) с автоподгрузкой моделей и автоматической фильтрацией `embed`-моделей.
- **Объединённый интерфейс (Master–Detail)**: отдельная вкладка «Модели» упразднена — управление серверами, адресами/портами, API-ключами и выбор активной модели объединены во вкладке **«Провайдеры»**.
- **Живой мониторинг статусов**: параллельный пинг всех включённых провайдеров каждые 5 секунд (`POST /api/providers/ping`) с индикаторами **Онлайн / Оффлайн / Выкл**, задержкой и сохранением конфигурации в `config.json` (`POST /api/providers/config`).

### Потоковая консоль (SSE) и улучшенный UX
- **Реальный стриминг ответов**: эндпоинт `/api/task/stream` передаёт ответ по мере генерации с отображением скорости (`tok/s`), времени до первого токена (`TTFT`), длительности и числа токенов.
- **Управление генерацией**: добавлены кнопка ⏹ **Стоп** (`AbortController`), ↻ **Повторить** и отправка сообщений по `Enter` (`Shift+Enter` для новой строки).
- **Защита от зацикливания и форматирование**: в модель отправляется только новый введённый фрагмент текста после последнего ответа (`lastEndRef`), удаляются тройные кавычки Markdown и сжимаются лишние пустые строки; высота рабочей области подогнана под экран без лишнего скролла.

### Обновлённые шапка, подвал и автоматизация патчей
- **Компактная шапка и информативный подвал**: кнопка **MD** перенесена в шапку вместо «Событий»; в правую часть подвала перенесены капсулы **RAM** и **VRAM** с визуальной шкалой заполнения памяти и кнопка **Перезапуск**.
- **Умная работа с патчами**: сканирование папки `Загрузки` пользователя, всплывающее окно при появлении нового патча с возвратом на текущую вкладку, автоархивация применённых патчей и тихий автоперезапуск при изменении `.py`-файлов без открытия дубликатов окон браузера (`BROWSER_OPENED` в `launcher.bat`).

## 3.6.0 (23.11.2026)

### Декомпозиция: движок патчей вынесен из UI (PR #13)
- **Новый модуль `patch_engine.py`**: чистое ядро движка патчей — `safe_path`, двухфазные атомарные транзакции, `TX_LOCK`, `expected_sha`, манифест, бэкапы. Импортируется без NiceGUI/FastAPI — тесты больше не тянут UI.
- **`main.py`**: UI-слой — REST-эндпоинты, аналитика проекта, логи; имена движка реэкспортированы для совместимости.
- **Тест `test_engine_module_is_ui_free`**: импорт `patch_engine` в свежем интерпретаторе не тянет `nicegui`/`uvicorn`/`fastapi`.
- **`CRIT_FILES`**: добавлен `patch_engine.py` — защита от удаления движка через панель.

### CI и гигиена репозитория (PR #11/#12)
- **CI** (`.github/workflows/ci.yml`): джоба `engine` — `pytest tests` на Python 3.12; джоба `frontend` — `npm ci` → `tsc --noEmit` → `vite build` на Node 20. Запуск на push в `main` и на PR.
- **Чистка корня**: удалены 43 одноразовых dev-скрипта и дампа (`fix_*`, `apply_*`, `diag_*`, `make*`, `show_*`, `*_patch*.py`, `restore_run_task.py`, `main.py.backup_before_project_fix`); история доступна в git-логе. `tester.docx` перенесён в `docs/`.
- **README**: исправлена битая ссылка `docs/PATCH_FORMAT.md` → раздел PATCHMASTER в `USER_GUIDE.md` и живой пример `patch/143.json`.

### Версионирование (PR #14)
- Версия поднята 3.5.3 → **3.6.0**: ощутимые архитектурные изменения (движок вынесен из UI, добавлен CI).
- Синхронизированы все носители строки версии: шапка `main.py`, `/api/status`, стартовый лог, React Header/Footer, README, ARCHITECTURE.md.

### sync.bat: очевидный отчёт о последнем merged PR (PR #17, #19)
- После `git pull --rebase` скрипт показывает **номер и описание последнего смерженного PR**, например: «security: волна 3 — B40 тампер-детект бэкапов, B43 запрет дубликатов patch_id, B44 строгий apply_diff - #18».
- Источник: `gh pr list --state merged`; fallback без `gh` CLI — заголовок merge-коммита из `git log --grep="Merge pull request #"`.

### Оборона производителя патчей: волна 1 (PR #15)
- **B25 — path traversal через `filename`**: только `basename` + обязательное `.json` + только внутри `PATCH_DIR`; легитимная загрузка тела патча по `patch_id` сохранена.
- **B26 — атомарная запись манифеста**: tmp + `os.replace` + fsync вместо `open('w')` — сбой в момент записи больше не обрезает `patch_manifest.json`.
- **B27 — all-or-nothing бэкапы**: любая ошибка `shutil.copy2` → пустой набор бэкапов → гейтинг A-01 штатно прерывает патч.
- **B28 — hardening `safe_path`**: отклоняются пустая строка/None, backslash-сепараторы и drive-буквы Windows; **B29** — pin-тест symlink-побега.
- **B30/B31 — чистота dry-run**: `preview_patch`/`test_apply` байтно не меняют ни файлы, ни бэкапы, ни манифест.
- Тесты: 63 → 71.

### Оборона производителя патчей: волна 2 — откат и транзакции (PR #16)
- **B32 — ложный «A-02» в цепочке откатов**: rollback берёт первый timestamp-бэкап операции (не перетирается), `_LATEST.bak` — только фолбэк для legacy-записей; цепочка p4→p3→p2 больше не «застревает» на p3.
- **B39 — остатки tmp после отказа середины записи**: tmp-мусор чистится по всем запланированным целям, не только по уже записанным.
- Тесты: 71 → 81.

### Оборона производителя патчей: волна 3 — security (PR #18)
- **B40 — тампер-детект бэкапов**: в манифесте фиксируется `backup_sha` (sha контента ДО apply); при rollback вся целостность (safe_path, существование, контрольная сумма) проверяется ДО первой записи на диск. Подменённый `.bak` → откат отказывается, файл не тронут, запись в манифесте не снята.
- **B43 — запрет дубликатов `patch_id`**: повторное применение патча по `applied` отклоняется («Патч … уже применён (повторное применение запрещено)»); после rollback переприменение разрешено — штатный путь «накат → откат → накат».
- **B44 — строгий `apply_diff`**: пустой diff, текст без валидных `@@`-ханков и ханки без единой строки `-`/`+` → понятный `ValueError` ещё до транзакции.
- Тесты: 81 → 88 (`test_B40_tampered_backup_detected_on_rollback`, `test_B43_duplicate_patch_id_rejected`, `test_B44_apply_diff_rejects_garbage` и др.).

## 3.5.3 HARDENED (22.11.2026, вошла в main через PR #13)

- **Неоднозначный `search_and_replace`**: несколько вхождений подстроки → громкая ошибка вместо тихой замены первого вхождения (B20).
- **`expected_sha`**: опциональное поле операции; SHA-256 файла на момент начала патча; несовпадение отвергает патч целиком.
- **Re-check диска**: между расчётом и записью диск перечитывается и сверяется с базовым SHA (B21).
- **`TX_LOCK`**: `apply_patch` и rollback сериализуются RLock'ом (B24); `get_engine` снова инициализируется внутри лока.
- **Путь к `tscheck.cjs`** вычисляется от `main.py`, а не от `BASE` (фикс для pytest с `tmp_path`).
- **Безопасность**: `/api/patches/delete` и `/api/patches/archive` — `os.path.basename` + обязательное `.json` (B22); CORS `allow_origins` вместо `*`; Vite dev-server слушает `127.0.0.1`.
- **Роуты**: `/api/patches/stats` больше не перекрыт `s_pvalidate_all` (B23).

## 3.5.2 HARDENED (19.11.2026, патчи 080–082)

- **Замок транзакций** (тогда `PATCH_LOCK`, ныне `TX_LOCK`): одна транзакция одновременно, защита от двойного клика (B12).
- **Детект устаревшего кода** (тогда `MAIN_HASH` — хеш `main.py`, ныне per-file SHA и `expected_sha`): отказ при изменении кода на диске вне панели (B19).
- **Идемпотентность `search_and_replace`** (B17): замена уже применена → операция возвращает содержимое без изменений.
- **Ротация манифеста** (B14): последние 100 записей `applied` / 500 `history` вместо бесконечного роста.
- **1 бэкап + ротация 10** (B16): имя по относительному пути с микросекундами (`src__App.tsx_<ts>.bak`) вместо тройного бэкапа.
- **Накопление операций** (B18): `compute_ops` складывает последовательные операции в кэше — 20 операций над одним файлом дают 1 запись и 1 бэкап.
- **Диф-движок** (B1–B5): хвостовой ` ` не создаёт фантомную пустую строку; CRLF не внедряет `
`; вставка `-N,0` вставляет после строки; тихий пропуск ханков заменён ошибкой.
- **Валидация перед записью** (B8): `ast.parse` для Python, `json.loads` для JSON, `tsc` (`tscheck.cjs`) для TS/TSX.
- **Песочница путей** (B9): `../` и абсолютные пути отклоняются. **Байтовый SHA-256 и сохранение переносов строк** (B11).

## Тесты (текущее плечо)

```bash
python -m pytest tests -v
# Исторический результат на v3.6.1: 88 passed (47 в tests/test_engine.py + 41 в tests/test_patching_hardcore.py)
```

- Тесты работают в `tmp_path` и не трогают реальный репозиторий.
- Покрытие: B1–B44, включая security-регрессы (path traversal, tampered-манифест, tampered-бэкап, дубликаты патчей).

## Исполняемые гейты из скиллов (skill gate)

- `scripts/skill_gate.py` (stdlib-only) исполняет секцию `gate:` из frontmatter скиллов над изменёнными файлами (`git diff origin/main...HEAD`), fail-closed: `GATE FAIL <skill> <check> <file>:<line>` + exit 1, JSON-отчёт `--report`.
- Гейты включены: `ui-contracts` (i18n-only, testid-on-interactive, version-sync для `src/**/*.tsx`), `repo-status` (branch-not-main, clean-worktree, no-divergence), `images-inline` (md-app-served-images для md). Legacy в `data/skills/<name>/gate-allowlist.txt`.
- Валидация `gate:` при load fail-closed (`core/skills/models.py::validate_gate`, manager). pre-push хук (opt-in `git config core.hooksPath .githooks`), CI-шаг в job `engine` + артефакт отчёта. Тесты: `tests/test_skill_gate.py` (11, tmp-git-репо).
