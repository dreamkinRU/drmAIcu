# studio/merge_gate — merge_gate workflow (Mistral Workflows)

Merge PR в `main` только после трёх условий одновременно: owner-approve (не stale), все required CI checks green, и одноразовый OTP из workspace secret. Fail-closed: нет токена/секрета/апрува — merge не выполняется. Ruleset на `main` дополнительно блокирует merge для merge-bot токена без approve+checks (двойное принуждение).

## Секреты (workspace, owner-only)
- **`merge_bot_token`** — fine-grained PAT: Repository access = only `dreamkinRU/drmAIcu`; Repository permissions: **Pull requests: Read and write**, **Checks: Read** (+Metadata read авто); expiration 30–90 дней, ротировать. → env `MERGE_BOT_TOKEN`.
- **`merge_otp`** — значение вида `pr:<номер PR>:<hex>` (hex = `openssl rand -hex 32`). → env `MERGE_OTP`. **Ротировать после каждого успешного merge** (новое случайное значение) — это и есть одноразовость.

## Деплой (managed, hardened)
- Deployment name: `drmaicu-merge-gate`, `hardened=true`, build_directory `studio/merge_gate`, Dockerfile `Dockerfile`.
- Биндинг секретов: `merge_bot_token` → `MERGE_BOT_TOKEN`, `merge_otp` → `MERGE_OTP` (Settings → Secrets на странице деплоя; из чужой сессии Secrets API даст 403).

## Запуск
```
execute_workflow(workflow_identifier="merge_gate", deployment_name="drmaicu-merge-gate",
  input={"repo": "dreamkinRU/drmAIcu", "pr": 221, "otp": "<hex из merge_otp>"})
```
Порядок действий owner: approve PR в GitHub UI → записать `pr:221:<hex>` в secret `merge_otp` → запустить merge_gate с этим otp → проверить result `{merged: true, sha}` → ротировать `merge_otp`.

## Локально
```bash
pip install -r requirements.txt
python -m pytest tests -q
```

## Поток данных
`verify_gate` (MERGE_BOT_TOKEN + MERGE_OTP + reviews + check-runs; fail-closed) → `do_merge` (`PUT /pulls/{n}/merge`, merge method) → `MergeGateOutput{merged, reason, merge_sha, approver}`.

## Live test
- merge_gate боевой прогон через PR (owner approve + OTP).
