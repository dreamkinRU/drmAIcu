# SANDBOX — OS-sandbox сторонних Python-плагинов и MCP-servers (Phase D, §6 ROADMAP_CONSOLIDATED)

Lane5 SANDBOX (issue #116): **R-060 · SANDBOX-01** (Windows, P1) и **R-061 · SANDBOX-02** (Linux, P2). Local-first: изоляция процессов локальная, облако не используется. Nikаких внешних сетевых вызовов из sandbox-кода.

## Архитектура

- `core/sandbox/__init__.py` — публичный контракт для lane8 (фиксируется, не ломать):
  - `verify_package(path: str) -> dict` — `{ok: bool, reason: str, signer: str, hash: str}`, **fail closed при любой ошибке** (missing path, symlink/reparse point FILE-01, unsigned package, untrusted signer, oversize > 512 МБ, любой exception → `ok=False`). `hash` — sha256 файла (для каталога — sha256 по отсортированному `relpath + sha256(bytes)`); `signer` — первая строка sidecar `<path>.sig` (файл) или `<path>/package.sig` (каталог); если в политике непустой `trusted_signers` — signer обязан в него входить.
  - `SandboxPolicy` (`core/sandbox/policy.py`) — allowlist сети (`network`: хосты/домены, суффикс-матч, `*` — любой) и файлов (`files`: префиксы путей, realpath, symlink → deny), `trusted_signers`, `enforce`, per-plugin `workers[plugin_id]`. Default-deny: пустые allowlist = всё запрещено. Хранение `data/sandbox/policy.json` (STORAGE_CONTRACT §8.1 envelope, atomic replace, fail closed на corrupt/unknown schema).
  - `check_runtime() -> dict` — какой OS-sandbox доступен на текущей ОС: `{platform, sandbox, available, detail, checked_at}`; `sandbox` = `appcontainer` | `restricted_token` (Windows) | `namespaces+seccomp` | `namespaces` (Linux) | `none`.
  - `build_launch_spec(argv, policy, plugin_id)` и `prepare_worker_launch(plugin_id, argv, popen_kwargs)` — спецификация запуска; если политика требует sandbox, а он недоступен — `SandboxBlocked` (fail closed) + запись `sandbox_unavailable` в journal.
- `core/sandbox/windows.py` — R-060: **AppContainer** (`CreateAppContainerToken` + `CreateProcessWithTokenW`, имя `drmAIcuSandbox`; без capability `internetClient`, если в allowlist сети нет внешних хостов — сеть deny) или fallback **restricted token** (`DuplicateTokenEx` + `CreateProcessWithTokenW` с `DISABLE_MAX_PRIVILEGES`). File capabilities — только из `policy.files`. Все win32-ctypes lazy (модуль импортируется на любой ОС).
- `core/sandbox/linux.py` — R-061: **namespaces + seccomp** через `preexec_fn`: `os.unshare(CLONE_NEWUSER|CLONE_NEWNS|CLONE_NEWPID|CLONE_NEWUTS|CLONE_NEWIPC (+CLONE_NEWNET при deny-сети))` + uid/gid map + `prctl(PR_SET_NO_NEW_PRIVS)` + `prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER)` с BPF-фильтром (default ALLOW, `SECCOMP_RET_KILL_PROCESS` для denylist: mount/umount2/pivot_root/ptrace/kexec*/module-*/reboot/swap*/iopl/ioperm/bpf/perf_event_open/open_by_handle_at/name_to_handle_at/unshare/setns; номера syscall — per-arch x86_64/aarch64).
- `core/sandbox/violations.py` — append-only journal `data/sandbox/violations.jsonl` (redaction SEC-02, cap 5 МБ, ротация) + метрика **`sandbox_violations_blocked`** (OBS-01 `core/obs.py`: counter + event `sandbox.violation`). Приёмка R-060: плагин без прав сети/файлов в allowlist не запускается; при попытке — блок + запись в journal + метрика.
- Интеграция (точечно, только эти файлы): `core/plugins/worker_process.py` — worker стартует в OS-sandbox, если `policy.json → workers[plugin_id].enabled=true` (fail closed, если sandbox недоступен); `core/plugins/permissions.py` — allowlist из permissions `sandbox.net.<host>` / `sandbox.fs.<path>` (`sandbox_allowlist()`, уровень WRITE).

## REST API (`api/routes_sandbox.py`, +1 строка в `api/__init__.py` ALL_ROUTERS)

- Read-only: `GET /api/sandbox/status` (check_runtime + policy + counters + ресурсы), `GET /api/sandbox/policy`, `GET /api/sandbox/violations?limit=`, `GET /api/sandbox/metrics?limit=` (sandbox.* counters/gauges/events OBS-01).
- Mutating (POST, **только origin-guard SEC-01**, глобальный middleware `local_origin_guard` в main.py): `POST /api/sandbox/verify` `{path}` → `verify_package` (fail closed в теле ответа); `POST /api/sandbox/check` `{kind: network|file, target}` → `{allowed}` (deny → violation + `sandbox_violations_blocked`); `POST /api/sandbox/policy/allow` `{kind, value, confirmation_token?}` — **CRITICAL**: без token → `confirmation_required` (single-use token, TTL 15 мин, params-hash — контракт Capability Gateway R-018, `core/plugins/confirmations.py`), с token → apply + atomic save.
- SSRF: внешние URL валидируются `guards.validate_url`; из sandbox-кода внешних сетевых вызовов нет.

## UI

`src/components/tabs/SandboxTab.tsx` + `TabId 'sandbox'` в `src/types/index.ts` + таб в `src/App.tsx` + кнопка 🛡️ в `src/components/layout/Header.tsx`. Статус runtime, allowlist, метрики `sandbox_violations_blocked`, verify_package, check доступа, CRITICAL-форма allowlist с confirmation token, журнал нарушений.

## Runtime-данные

`data/sandbox/` — только README в git; `policy.json`, `violations.jsonl`, `config.json`, `*.tmp` — в `.gitignore` (см. `data/sandbox/README.md`).

## Тесты

`tests/test_sandbox_core.py` (контракт verify_package/policy/check_runtime/prepare_worker_launch), `tests/test_sandbox_windows.py` (моки `sys.platform`/ctypes: AppContainer vs restricted token vs none, deny-сеть → без internetClient), `tests/test_sandbox_linux.py` (BPF-структура фильтра, namespaces, preexec-моки + платформенный смоук с skip если userns недоступен), `tests/test_sandbox_api.py` (e2e REST: read-only 200, mutating без Origin → 403, verify fail closed, check deny → violation + counter, policy/allow CRITICAL confirmation flow), `tests/test_sandbox_ui.py` (source-level контракты UI/docs). Запуск: `python -m pytest tests/test_sandbox_*.py -q`.

## Связь со screen guardrails (lane23 SCREEN-GUARD, issue #148: R-088/R-089)

OS-sandbox изолирует processes плагинов/MCP (выше), а `core/screen/guardrails.py` — guardrails самих экранных действий drmAIcu: whitelist/blacklist приложений и окон, запрет injection в системные окна (UAC/Credential UI/пароли), fail-closed «неизвестное приложение/окно → block», политика в `data/screen/guardrails.json` (gitignored), нарушения в OBS-01; наблюдаемый READ-режим «что видит агент» — `GET /api/screen/context` (read-only, redaction паролей). Подробно — [SCREEN_AUTOMATION.md §10](SCREEN_AUTOMATION.md).
