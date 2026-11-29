# data/privacy — runtime-состояние приватного режима (lane29 PRIVACY, R-099, issue #159)

В git лежит только этот README. Runtime-файлы — НЕ коммитить (см. `.gitignore`):

- `state.json` — envelope STORAGE_CONTRACT §8.1 `{owner: 'privacy', schema_version: 1, data: {privacy_mode, updated_at, note}}`; запись atomic (fsync, os.replace), fail-closed на unknown schema_version (no downgrade); CORRUPT/UNKNOWN_SCHEMA читаются как privacy_mode=ON.
- `journal.jsonl` — append-only журнал переключений режима и блокировок, redaction SEC-02, cap 1 MB.
- `*.tmp` — временные файлы atomic-write.

При `privacy_mode=ON` все внешние (non-loopback) вызовы запрещены fail-closed ДО сети: router/failover cloud-hops, MCP external, исходящие URL провайдеров (только loopback). Redaction секретов — всегда (SEC-02, `api.shared.redact_text`). См. `docs/PRIVACY.md`.
