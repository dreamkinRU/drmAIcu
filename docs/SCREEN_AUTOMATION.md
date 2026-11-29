# SCREEN_AUTOMATION — OS-автоматизация drmAIcu (lane4 SCREEN-AUTO, Phase C)

Версия 1.0 · 28.11.2026 · issue #107 · R-048 (SCREEN-03) + R-049 (SCREEN-04) · ветка `vibe/lane4-screen-auto-phase-c-df2011` (draft PR).

UIA-first + vision-fallback OS-автоматизация поверх локального VLM: drmAIcu видит экран и действует в ОС, но **каждое действие — только через Capability Gateway (R-018) с явным подтверждением**, CRITICAL — с single-use confirmation token, а CRITICAL-шаги дополнительно проходят VLM pre-check (visual gate). Автономный режим выключен. ADR-13.

## 1. Архитектура

```
UI (AutoTab) / agent / REST ──► api/routes_screen_auto.py ──► Capability Gateway (R-018, agent_engine.py)
                                                        │  screen.* capabilities (runtime-регистрация)
                                                        ▼
                                          core/screen/automation.py (R-048)
                                          ├─ resolve target: UIA (comtypes, Windows) → vision (capture+vision) → coords
                                          ├─ CRITICAL → core/screen/gate.py precheck (R-049, fail-closed)
                                          └─ input: pyautogui / pyperclip (lazy, FAILSAFE)
                                          метрики screen.* → core/obs (OBS-01); журнал → data/screen/automation.jsonl
```

Зависимости SCREEN-CAP (issue #106, владелец — другая lane; здесь только чтение контрактов, lazy import): `core/screen/capture.py` — `capture(monitor=0) -> {"png": bytes, "width", "height", "at"}`; `core/screen/vision.py` — `describe(image_png, prompt, model=None) -> {"text", "elements", "model", "vram_mb"}`. Все тяжёлые зависимости (pyautogui/pyperclip/comtypes/win32api) — lazy import; модули `core/screen/{automation,gate}.py` импортируются stdlib-only.

## 2. Capabilities `screen.*` (R-018)

Регистрируются runtime в gateway (`OSAutomation.register_capabilities`, idempotent) и исполняются только через `engine.execute_capability`:

| Capability | Permission | Policy | Действие |
|---|---|---|---|
| `screen.click` / `screen.double_click` / `screen.move` / `screen.drag` | `screen.write` | confirm | мышь по x/y или target |
| `screen.scroll` | `screen.write` | confirm | скролл amount |
| `screen.type` | `screen.write` | confirm | ввод текста (max 2000 симв., не логируется) |
| `screen.hotkey` / `screen.press` | `screen.write` | confirm | клавиши из allowlist |
| `screen.clipboard_set` / `screen.clipboard_get` | `screen.write` | confirm | буфер обмена (max 10000, чтение — тоже WRITE: буфер может содержать секреты) |
| `screen.delete` | `screen.delete` | **critical** | удаление в UI — VLM pre-check + confirmation token |
| `screen.batch` | `screen.write` | confirm | цепочка шагов (1..50), fail-fast, abort между шагами |

WRITE → `confirmation_required` (pending, approve → single-use token); CRITICAL → token обязателен (TTL 15 мин, привязка к params-hash). Повторное использование token → `confirmation_invalid`. `params.autonomous=true` → `autonomous_disabled` (автономного режима нет).

## 3. Резолв цели (UIA-first → vision-fallback → coords)

1. `x/y` в params — сразу (с bounds-check по размеру экрана).
2. `target` — UIA (comtypes `UIAutomationClient`, BFS по дереву с лимитом глубины/узлов, совпадение по Name/AutomationId) на Windows.
3. vision-fallback — `capture()` → `vision.describe(png, LOCATE_PROMPT)` → `match_element` (нормализованное совпадение name/label/role, score ≥ 0.5 с учётом confidence) → центр bbox.
4. Не резолвится → `target_not_resolved`, действие не выполняется.

## 4. Visual gate (R-049, SCREEN-04)

`core/screen/gate.py` — VLM pre-check перед CRITICAL (и перед любым target-действием): capture → vision (`PRECHECK_PROMPT`: target_found / wrong_element / elements) → verdict.

- `allowed=true` → координаты цели, действие выполняется (после confirmation).
- wrong-element / target не найден → `allowed=false`, действие **блокируется** (`gate_blocked`), counter `screen.gate.check:result=blocked`.
- CRITICAL + vision/capture недоступен → **fail-closed** (`vision_failed`/`capture_failed` → blocked). Non-critical — best-effort (allowed с пометкой).
- Метрика: gauge `screen.computer_use_success_rate` = passed/(passed+blocked), цель Phase C ≥ 60%; `gate_stats()` в `/api/screen-auto/metrics`.

## 5. REST API (`api/routes_screen_auto.py`, +1 строка в `api/__init__.py` ALL_ROUTERS)

Read-only: `GET /api/screen-auto/status` (backends, autonomous=false, screen size, capabilities, ресурсы RAM/VRAM), `GET /api/screen-auto/capabilities`, `GET /api/screen-auto/metrics` (screen.* counters/gauges + gate stats + targets), `GET /api/screen-auto/journal` (redacted).

Mutating (POST, origin-guard SEC-01 как все /api/*): `POST /api/screen-auto/action` {action, params, confirmation_token?}; `POST /api/screen-auto/batch` {steps[], confirmation_token?} — только после подтверждения; `POST /api/screen-auto/gate/check` {step} — pre-check без выполнения; `POST /api/screen-auto/abort` — fail-safe abort (batch остановится, новые действия → `aborted`).

## 6. Безопасность

- Любое действие вне окна drmAIcu — только после явного confirmation (CRITICAL — token); автономный режим запрещён.
- Журнал `data/screen/automation.jsonl` — redaction (SEC-02), никогда не пишется содержимое ввода (type/clipboard — только длины); скриншоты — только в памяти процесса VLM (в пределах экрана, без системных данных вне него), на диск не сохраняются (`data/screen/shots/` в .gitignore на случай debug).
- Координаты валидируются в пределах экрана; pyautogui FAILSAFE (угол экрана — abort); throttle между действиями; abort-flag останавливает batch.
- Origin/host guard (SEC-01) на всех mutating /api/screen-auto/*; correlation ID — X-Correlation-ID; метрики — core/obs.

## 7. UI

Tab «🖱️ Авто» (TabId `auto`): `src/components/tabs/AutoTab.tsx` — статус backends, success-rate gauge vs цель 60%, список capabilities screen.*, форма действия (action + params JSON + confirmation token), batch, gate pre-check, abort, журнал. Регистрация: `src/App.tsx`, кнопка в `src/components/layout/Header.tsx`, типы в `src/types/index.ts`.

## 8. Тесты

`tests/test_screen_auto_gate.py`, `tests/test_screen_auto_automation.py`, `tests/test_screen_auto_api.py` (56) — моки input/UIA/capture/vision, без экрана и моделей; e2e REST через TestClient со slim-app (как main.py: local_origin_guard + ALL_ROUTERS); confirmation-flow прогоняется на настоящем `CapabilityGateway` (WRITE→confirmation_required→token→done, CRITICAL→token, single-use, autonomous_disabled, batch).

## 9. UIA-аудит (R-085 · SCR-01 · lane18, issue #138)

Аудит UIA/pywinauto на Windows: какие приложения доступны через UI Automation, а какие — нет; матрица «приложение → доступно» на реальной машине + рекомендации, где нужен vision-fallback.

- `core/screen/uia_audit.py` — **read-only enumeration** UIA-дерева (`UIABackend.walk()`, никаких Invoke/SetValue — действий на экране нет, CRITICAL-gate не требуется): `probe_backends()` (comtypes/pywinauto/win32api/psutil, lazy), `list_top_windows()`, `audit_app()` → verdict `yes` (интерактивных ≥ `interactive_min` и без depth-limit) / `partial` (дерево раскрылось, интерактивных мало) / `no` (enumeration упал или дерево пустое); `vision_fallback = accessible != 'yes'`. `run_audit(targets?, max_apps?, max_depth?, max_nodes?)` → отчёт `data/screen/uia_audit.json` (atomic write, redaction SEC-02, .gitignore — машинно-генерируемый) + journal `kind=uia_audit` + OBS `screen.uia.audit.*`; `load_audit()`/`audit_status()` — чтение кэша. Без comtypes (не Windows) — `UIAUnavailable` → 503.
- REST `api/routes_screen_auto.py`: read-only `GET /api/screen-auto/uia/audit` (probe + кэш + summary + recommendations); mutating (origin-guard SEC-01, запись локального отчёта): `POST /api/screen-auto/uia/audit/run` {targets?, max_apps?, max_depth?, max_nodes?}.
- `core/screen/automation.py`: `UIABackend.walk(max_depth, max_nodes)` (BFS, read-only) + опциональная инъекция `client=` (тесты/аудит); `find()` без изменений.
- Рекомендации (`report.recommendations`): для каждого `vision_fallback`-приложения — резолв target через vision-fallback (capture + VLM + `match_element`), CRITICAL — через gate (R-049); comtypes/pywinauto не установлены — `pip install comtypes pywinauto`.
- UI: панель «UIA-аудит (R-085)» в `AutoTab.tsx` (probe-чипы comtypes/pywinauto/win32api, запуск аудита, таблица apps: accessible/узлы/интерактивные/vision-fallback, рекомендации).
- Тесты: `tests/test_screen_uia_audit.py` (fake UIA-клиент: yes/partial/no, redaction, targets-фильтр, caps; e2e REST slim-app: 403 без Origin, 200 с отчётом, 503 uia_unavailable).

## 10. Guardrails + наблюдаемый READ-режим (lane23 SCREEN-GUARD, issue #148): R-088 / SCR-04 + R-089 / SCR-05

Первая из пары screen-лейн (lane22 от неё не зависит). Fail-closed: неизвестное приложение/окно — действие блокируется, а не разрешается.
- `core/screen/guardrails.py` (новый, stdlib-only на import) — политика guardrails в `data/screen/guardrails.json` (runtime, .gitignore; envelope STORAGE_CONTRACT §8.1 `guards.storage_envelope('core/screen', data, 1)` + `guards.atomic_write_json`; чтение fail-closed через `guards.load_json_storage`: corrupt/unknown schema → дефолты, `unknown='block'`; перезапись файла с unknown schema запрещена — `GuardrailPolicyLocked`, no downgrade). Политика: `enabled`, `unknown` (`block`|`allow`), `apps`/`windows` `{whitelist, blacklist}` (по process name / window title, normalized substring), `system_windows` `{block, patterns}` (UAC, Credential UI, Windows Security, sign-in — запрет на💯/injection в системные окна), `sensitive` `{block, patterns}` (эвристики AutomationId/Name/ClassName: password/passwd/credential/api key/…), `redact_values`. `check_action(action, params, context)` → verdict `{allowed, reasons, checks}`; нарушения → OBS-01 counter `screen.guardrails.violation:reason=…,action=…` + event + journal `kind=guardrails_violation` (redaction SEC-02). `redact_element` — redaction sensitive-полей для READ-режима.
- REST (`api/routes_screen_auto.py`, свои эндпоинты): read-only `GET /api/screen-auto/guardrails` (policy + state + violations summary), `GET /api/screen-auto/guardrails/violations` (counters + события OBS); mutating (origin-guard SEC-01): `POST /api/screen-auto/guardrails/check` {action?, params?, context?{title?, process?, element?}} → verdict (fail-closed), `POST /api/screen-auto/guardrails/policy` {policy: {...}} → validate + merge + atomic save (400 invalid_policy, 409 policy_locked).
- R-089 READ-режим (`core/screen/uia_audit.py`, расширение — `read_context()`): read-only snapshot «что видит агент» — top-окна (`list_top_windows`) + UIA-дерево активного окна (или по фильтру `window`), только enumeration (GetRootElement/FindAll/Current*; никаких Invoke/SetValue/ввода), redaction: sensitive-поля → `***`, SEC-02 секреты → `redact_obj`; в файлы не пишет (journal counts + OBS `screen.context.*`). REST read-only `GET /api/screen/context?max_windows=&max_depth=&max_nodes=&tree=&window=` в `api/routes_screen.py` → список окон + UIA-дерево, `correlation_id`; 503 `uia_unavailable` без comtypes.
- UI: `src/components/tabs/ScreenTab.tsx` — секция «Guardrails (R-088)»: индикатор политики (enabled/unknown/whitelist-blacklist счётчики/system_windows/sensitive), violations, pre-check форма, добавление в whitelist/blacklist; секция «Что видит агент (R-089)»: окна + UIA-дерево (sensitive → `***`). Типы — `src/types/index.ts` (`ScreenGuardrails*`, `ScreenContext*`).
- Тесты: `tests/test_screen_guardrails.py`, `tests/test_screen_read_context.py` (fake-UIA, без машины: whitelist/blacklist/system-window/sensitive, fail-closed corrupt/unknown-schema, locked schema, violations в OBS+journal, redaction паролей, e2e REST 403 без Origin / 200 / 400 / 409 / 503).
- См. также `docs/SANDBOX.md` (связь с OS-sandbox политиками) и `docs/SCREEN.md`.
## 10. UIA-first действия (R-087 · SCR-03 · lane22, issue #147)
UIA-first действия по элементу: клик / двойной клик / ввод текста / горячие клавиши.
Резолв цели: `x/y` → координаты; иначе vision-index (R-086: query → label/text → needle) → UIA-first поиск элемента (comtypes, BFS с лимитами max_depth/max_nodes, match по Name/AutomationId, score ≥ match_min_score) → UIA pattern (Invoke для click, Value.SetValue для type — без буфера обмена и координатного ввода); vision-fallback, если UIA недоступен / элемент не найден / приложение без UIA (index bbox_abs → координаты через input backend; пустой индекс может быть обновлён capture+VLM при index_refresh).
- `core/screen/uia_actions.py` — новый: `UIAActions` (`resolve`/`execute`/`status`), `UIAActionClient` (BFS-find + Invoke/Value/SetFocus), `UIA_ACTION_SPECS` (click/double_click/type/hotkey), валидация params, rate limit (`min_interval_sec` throttle + `max_per_minute` скользящее окно 60 с), abort fail-safe.
- Безопасность: эвристика password-поля (Name/AutomationId/ClassName: password|passwd|passphrase|pwd|pin|secret) — `type` требует `allow_password_field=true` (→ `password_field_blocked`); системный диалог (class `#32770` / системный процесс) — block без `allow_system_dialog=true` (→ `system_dialog_blocked`). Вводимый текст невер не пишется в журнал (только text_chars), redaction SEC-02.
- Все действия — capabilities `screen.uia.click` / `screen.uia.double_click` / `screen.uia.type` / `screen.uia.hotkey` (permission `screen.write` → WRITE/confirm через Capability Gateway R-018, single-use token; `params.autonomous=true` → `autonomous_disabled`). `params.dry_run=true` — план без ввода (`plan`: backend/point/pattern/element).
- `core/screen/index.py`: + `uia_needles(el)` (label/text элемента → needle для UIA) и `resolve(q)` (query + `uia_needles` + `point` = центр bbox_abs).
- REST `api/routes_screen_auto.py`: read-only `GET /api/screen-auto/uia/actions` (specs, backends, index, limits, rate); mutating (origin-guard SEC-01): `POST /api/screen-auto/uia/resolve` {target?, x?, y?, monitor?} — dry-run резолв без ввода и без confirmation; `POST /api/screen-auto/uia/action` {action, params, confirmation_token?} — через Gateway. `POST /api/screen-auto/abort` также ставит abort-флаг UIA-действий.
- Журнал `data/screen/journal.jsonl` `kind=uia_action`; OBS-01 `screen.uia.action.*` / `screen.uia.resolve.*` / gauge `screen.uia.last_ms`.
- UI: панель «UIA-first действия (R-087)» в `ScreenTab.tsx` (новый подкомпонент `ScreenUiaActionsPanel.tsx`): target + action + dry-run → «Разрешит», выполнение через token; типы `src/types/index.ts` (`ScreenUia*Response`).
- Тесты: `tests/test_screen_uia_actions.py` (31: fake UIA-клиент с patterns Invoke/Value, vision-fallback через index/refresh, password/dialog heuristics, dry-run, rate limit, gateway confirmation single-use, e2e REST origin-guard 403/200).
