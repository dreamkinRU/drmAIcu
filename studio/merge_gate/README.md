# studio/merge_gate — merge_gate workflow (Mistral Workflows)

Merge PR в `main` только после: все required CI checks green + одноразовый OTP из workspace secret `MERGE_OTP` (записать секрет может только owner — это и есть человеческое подтверждение; GitHub запрещает автору апрувить свой PR, поэтому review-approve как канал не используется). Fail-closed: нет токена/секрета, неверный OTP, red checks — merge не выполняется. Ruleset на `main` дополнительно блокирует прямой push в main и merge без green checks для merge-bot токена (двойное принуждение).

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
Порядок действий owner: PR с green CI → записать `pr:221:<hex>` в secret `merge_otp` → запустить merge_gate с этим otp → проверить result `{merged: true, sha}` → ротировать `merge_otp` (новый случайный hex).

## Локально
```bash
pip install -r requirements.txt
python -m pytest tests -q
```

## Поток данных
`verify_gate` (MERGE_BOT_TOKEN + MERGE_OTP + PR state + check-runs; fail-closed) → `do_merge` (`PUT /pulls/{n}/merge`, merge method) → `MergeGateOutput{merged, reason, merge_sha}`.
- live-test 2: merge через merge_gate + OTP (PR #226).
