# data/sandbox — runtime-данные OS-sandbox (lane5 SANDBOX, issue #116, R-060/R-061)

В git лежит только этот README. Runtime-файлы создаются автоматически и НЕ коммитятся (см. `.gitignore`: `data/sandbox/policy.json`, `data/sandbox/violations.jsonl`, `data/sandbox/config.json`, `data/sandbox/*.tmp`).

## Runtime-файлы

- `policy.json` — STORAGE_CONTRACT §8.1 envelope `{owner: "core/sandbox", schema_version: 1, data}`: allowlist сети (`network`: хосты/домены, `*` — любой), файлов (`files`: префиксы путей), `trusted_signers` (для `verify_package`), `enforce`, per-plugin `workers[<plugin_id>] = {enabled, network, files}`. Запись — только через `POST /api/sandbox/policy/allow` (CRITICAL, single-use confirmation token, TTL 15 мин). Default-deny: пустые allowlist = сеть/файлы запрещены. Чтение fail closed (`guards.load_json_storage`, corrupt/unknown schema → default-deny).
- `violations.jsonl` — append-only journal блокировок (redaction SEC-02, cap 5 МБ с ротацией): `network_blocked` / `file_blocked` / `verify_failed` / `sandbox_unavailable` / `policy_allow`. Каждая запись инкрементит counter `sandbox_violations_blocked` (OBS-01, `core/obs.py`).
- `config.json` — опциональный runtime-конфиг (например, `enforce: true` — обязать sandbox для всех workers).

## OS-sandbox

- Windows (R-060, SANDBOX-01): AppContainer (`CreateAppContainerToken` + `CreateProcessWithTokenW`, без internetClient при deny-сети) или restricted token (`DISABLE_MAX_PRIVILEGES`) — `core/sandbox/windows.py`.
- Linux (R-061, SANDBOX-02): namespaces (`unshare` user/mount/pid/uts/ipc + net при deny-сети) + seccomp BPF denylist через `prctl` — `core/sandbox/linux.py`.
- Worker плагина запускается в sandbox только если `policy.json → workers[<plugin_id>].enabled=true`; если sandbox недоступен — fail closed (worker не стартует, запись `sandbox_unavailable` в journal) — `core/plugins/worker_process.py` + `core/sandbox.prepare_worker_launch`.

Контракт для lane8: `core/sandbox/__init__.py` — `verify_package(path) -> {ok, reason, signer, hash}` (fail closed), `SandboxPolicy`, `check_runtime()`. См. `docs/SANDBOX.md`. В тестах runtime НЕ используется — моки/fixtures (`tests/test_sandbox_*.py`).
