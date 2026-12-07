# drmAIcu - Universal AI-Guardian

**Версия 4.1.167 Vision** · Обновлено: 03.12.2026 · Единый источник версии — `version.py` · Включает PR #10–#282 и патчи 144–176

**Начало работы для всех AI-агентов и новых разработчиков:** сначала прочитайте [docs/ROADMAP_CONSOLIDATED.md](docs/ROADMAP_CONSOLIDATED.md) — единый актуальный план, приоритеты, критерии приёмки и журнал передачи. Затем изучите HANDOFF и профильные контракты. После каждой задачи обновляйте ROADMAP_CONSOLIDATED вместе с изменениями; не начинайте работу с нуля.

## Описание

Универсальный AI-Guardian с поддержкой локальных и облачных LLM-провайдеров, SSE-стримингом в консоли и движком журналируемых crash-recoverable патчей.

## Возможности

### 🤖 AI-движок, роутер и провайдеры (v4.0.x Vision)
- ✅ **Локальные движки — first (ADR-09/ADR-16)**: **Ollama**, **Strata** (`127.0.0.1:47831/v1`), **LM Studio** (`localhost:1234/v1`), **Bionic AI** (`localhost:1235/v1`) + **встроенный llama.cpp** (R-073: внешний `llama-server` на порту 8090 или embedded llama-cpp-python, hot-swap, VRAM-claims, SSRF local-only); облако — только opt-in fallback: **Groq**, **OpenRouter**, **Together AI**, **Hugging Face**, **Gemini**
- ✅ **Единый Inference Router (R-096/R-118)**: `route()` + envelope `sse-v1`, kinds `judge`/`fast`, политики в `data/router/policy.json` (no-cloud toggle, preferred_provider_by_kind, max_vram_gb), REST `/api/router/*` + симуляция `/api/router/simulate`, чип no-cloud в RouterTab
- ✅ **Доступность провайдеров (v4.0.1, owner decision §12.3 п.1)**: read-only `GET /api/providers/availability` — cloud-ключи как bool+квоты (секреты не раскрываются), `local_engines` + режимы llama.cpp (`external_server`/`embedded`)
- ✅ **Единая вкладка «Провайдеры» (Master–Detail)**: живой опрос статусов каждые 5 секунд, тумблеры вкл/выкл, настройка хоста/порта/API-ключа и выбор активной модели в одном окне
- ✅ **Автоподгрузка и фильтрация моделей**: автоматическое скрытие `embed`-моделей из списков локальных серверов; **Local Model Manager** (R-095/R-097/R-098): скачивание GGUF, bench (tok/s+TTFT), VRAM offload-advisor (`n_gpu_layers` по свободной VRAM)
- ✅ **Потоковая консоль (SSE)**: стриминг ответов в реальном времени с телеметрией (`tok/s`, `TTFT`, токены), остановкой (`AbortController`), повтором запроса и отправкой по `Enter`
- ✅ **Fast / Judge режимы**: быстрая генерация или multi-модельный выбор с судьёй и автоматическим retry; **vibe-pipeline** (R-111): N вариантов → self-check (R-092, worktree+pytest/typecheck, fail-closed) → judge → winner
- ✅ **Локальный голос (R-107/R-108, RU-only по решению владельца §12.3 п.2)**: ASR faster-whisper + TTS Piper из `data/voice/models/`, VRAM-aware tier + LRU-eviction, `language=ru` clamp; cloud TTS — только opt-in
- ✅ **Доменные статусы (волна 8, R-121/R-124/R-125/R-126)**: read-only `GET /api/mcp/domain/status`, `/api/voice/domain/status`, `/api/screen/domain/status`, `/api/vibe/autonomy/status` + панели в McpTab/VoiceTab/ScreenTab/AutoTab (poll 15s)

### 🔒 Безопасность и надёжность движка патчей
- ✅ **Crash-recoverable multi-file transaction**: журнал до первой записи и восстановление после аварии; внешним читателям не обещается атомарная видимость набора файлов
- ✅ **Замок транзакций**: `TX_LOCK` сериализует `apply`/`rollback` — одна транзакция одновременно
- ✅ **Детект устаревшего кода**: сверка с базовым SHA перед записью (`expected_sha` в операции + re-check диска между расчётом и записью); патч целиком отказывается применяться, если код на диске изменился вне панели
- ✅ **Screen guardrails (R-088)**: whitelist/blacklist приложений/окон, блок injection в UAC/Credential UI и пароли, fail-closed unknown→block, политики в `data/screen/guardrails.json`; **UIA-first действия (R-087)** и READ-контекст экрана с redaction (R-089, `GET /api/screen/context`)
- ✅ **deny-by-default для permissions (R-147, v4.0.0)**: unknown permission → CRITICAL (`classify_permission`/`unknown_permission_guard`), read-only `GET /api/security/permissions`, отчёт `core/audit`
- ✅ **Неоднозначность запрещена**: `search_and_replace` падает, если подстрока входит в файл несколько раз (вместо тихой замены первого вхождения); неподходящий `find` даёт явную ошибку, а не тихий no-op
- ✅ **Накопление операций**: 20 операций над одним файлом складываются корректно, а не перезаписывают друг друга (B18)
- ✅ **Ротация манифеста**: последние 100 applied / 500 history
- ✅ **1 бэкап + ротация 10**: один timestamp-бэкап + `_LATEST.bak` на операцию, старые бэкапы автоматически удаляются ротацией (максимум 10 на файл); в манифесте — относительные пути от корня проекта
- ✅ **Fail-closed TS/JS validation**: PASS / FAIL / UNAVAILABLE; отсутствие Node.js, валидатора или timeout больше не маскируются под успешную проверку
- ✅ **Байтовый SHA-256**: контроль целостности с сохранением CRLF/LF (B11)
- ✅ **Песочница путей**: `../` и абсолютные пути отклоняются (B9)
- ✅ **300+ тестов**: покрывают все критические дефекты движка (B1–B44), включая security-регрессы (path traversal, tampered-манифест, tampered-бэкап, дубликаты патчей)

- ✅ **Память агента и RAG (R-119/R-113/R-115)**: долговременная память (jsonl, REST `/api/memory/*`), просмотр контекста, RAG по `docs/`; **vibe-пресеты** (R-122, `/api/vibe/presets`); **алерты по метрикам obs** (R-123, `/api/obs/alerts`)
- ✅ **Регрессионные тесты hardening**: повреждённый crash-журнал, недоступный TypeScript validator, browser-origin guard, Resource Governor и redaction Git credentials; актуальный итог — в GitHub Actions CI; **DoD-аудит** (`docs/DOD_AUDIT.md`, R-137..R-146) + pyflakes-gate (LINT-01, PR #186)

### 🛠️ Управление проектом и мониторинг
- ✅ **Мониторинг RAM / VRAM в подвале**: визуальные шкалы заполнения памяти в реальном времени и кнопка перезапуска панели
- ✅ **Автообнаружение патчей**: сканирование `patch/` и папки `Загрузки`, модальное окно применения, автоархивация и тихий рестарт при `.py`-патчах
- ✅ **Умный анализатор файлов**: поиск дубликатов по MD5, мусора, устаревших версий (`_v3`, `_fixed`, `_ru`) с откатом через `project_archive/`

## Установка

```bash
git clone [https://github.com/dreamkinRU/drmAIcu.git](https://github.com/dreamkinRU/drmAIcu.git)
cd drmAIcu
pip install -r requirements.txt
npm ci
```

Воспроизводимая установка: Python-зависимости — `requirements.txt` (для тестов — ещё `pip install -r requirements-dev.txt` с pytest), frontend — строго по lock-файлу `npm ci` (`package-lock.json`; `npm install` — только если lock менялся локально). Аудит зависимостей — `tests/test_deps_audit.py` (DEP-01): неиспользуемые пакеты из `package.json` удалены, lock синхронизирован.

## Запуск

```bash
launcher.bat
```

Откройте http://127.0.0.1:5173 в браузере.

## Тестирование движка патчей

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest tests -v
```

Ожидаемо: **1699 passed, 1 skipped** (full suite зафиксирован на v4.1.3; далее прирост тестов в v4.1.4–v4.1.13) (CI green: pytest на Ubuntu+Windows, typecheck/build/test:frontend — регресс покрывает детекторы двоичного журнала B1–B44 и все lane v4.0.x–v4.1.x). Текущий статус плана — docs/ROADMAP_CONSOLIDATED.md §9.5.

Полный backend suite запускается на Ubuntu и Windows через GitHub Actions; frontend typecheck/build — на Ubuntu. Результаты конкретного PR смотрите во вкладке Checks.

## Документация

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — архитектура системы, эндпоинты и механизмы безопасности
- [docs/STORAGE_CONTRACT.md](docs/STORAGE_CONTRACT.md) — контракт надёжности и миграционный статус persistence-компонентов
- [docs/ROADMAP_CONSOLIDATED.md](docs/ROADMAP_CONSOLIDATED.md) — **первый документ для всех агентов**, единый план развития и статусы задач (дальнейший план v4.1+ — §9.4)
- [docs/ROADMAP_ARCHIVE.md](docs/ROADMAP_ARCHIVE.md) — выполненные фазы roadmap (архив; §9.3 — приоритизированный остаток R-148..R-161)
- [docs/DOD_AUDIT.md](docs/DOD_AUDIT.md) — DoD-аудит: 10 полей на каждую lane (R-137..R-146)
- [docs/HANDOFF.md](docs/HANDOFF.md) — правила, ограничения и история передачи работы
- [docs/USER_GUIDE.md](docs/USER_GUIDE.md) — руководство пользователя и формат патчей
- [docs/NEW_FEATURES.md](docs/NEW_FEATURES.md) — описание возможностей по версиям
- [docs/CHANGELOG.md](docs/CHANGELOG.md) — полная история изменений
- Формат патчей — см. раздел PATCHMASTER в [docs/USER_GUIDE.md](docs/USER_GUIDE.md) и живой пример `patch/143.json`
- [docs/PLUGIN_SYSTEM.md](docs/PLUGIN_SYSTEM.md) — описание системы плагинов
- [docs/PLUGIN_API_CONTRACT.md](docs/PLUGIN_API_CONTRACT.md) — контракт Plugin API для разработчиков
- [docs/UPDATE_MANAGER.md](docs/UPDATE_MANAGER.md) — трёхэтапное безопасное обновление приложения

Вся документация собрана в `docs/`, в корне — только этот README.md.

## Лицензия

MIT
