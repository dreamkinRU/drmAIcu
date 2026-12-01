# studio/merge_gate — merge_gate + issue_otp (Mistral Workflows)

Merge PR в `main` только после: все required CI checks green + одноразовый OTP. OTP выпускается workflow `issue_otp` и хранится как sha256-хеш (+pr +exp) в выделенном приватном репо `dreamkinRU/drmaicu-gate-state` (файл `.merge-gate/otp.json`; `dreamkinRU/dreamkin` archived и read-only, туда писать нельзя); `merge_gate` сверяет хеш, удаляет файл после успешного merge (single-use). Fail-closed везде. Ruleset на `main` дополнительно блокирует прямой push и merge без green checks.

## Секреты (workspace, owner-only)
- **`merge_bot_token`** — fine-grained PAT: Repository access = **Only select repositories: `dreamkinRU/drmAIcu` + `dreamkinRU/drmaicu-gate-state`**; Repository permissions: **Contents: Read and write**, **Pull requests: Read and write** (Checks: Read если доступен); expiration 30–90 дней. → env `MERGE_BOT_TOKEN`. Секрет `MERGE_OTP` больше не нужен (можно отвязать от деплоя).

## Деплой (managed, hardened)
- Deployment `drmaicu-merge-gate`, `hardened=true`, build_directory `studio/merge_gate`; биндинг только `merge_bot_token` → `MERGE_BOT_TOKEN`.

## Flow на каждый merge (ноль кликов в UI, без redeploy)
1. `execute_workflow(workflow_identifier="issue_otp", deployment_name="drmaicu-merge-gate", input={"pr": 226, "ttl_minutes": 15})` → в result выполнения возвращается `otp` (видно только инициатору).
2. `execute_workflow(workflow_identifier="merge_gate", deployment_name="drmaicu-merge-gate", input={"repo": "dreamkinRU/drmAIcu", "pr": 226, "otp": "<hex>"})` → `{merged: true, merge_sha}`; OTP-файл удалён (single-use).

Негатив: wrong/expired OTP, другой pr, закрытый PR, red checks → `{merged: false, reason}`.

## Локально
```bash
pip install -r requirements.txt
python -m pytest tests -q
```

## Поток данных
`issue_otp`: mint_otp → запись hash в приватный репо → `IssueOtpOutput{otp,...}`.
`merge_gate`: verify_gate (MERGE_BOT_TOKEN + чтение otp-state + PR state + check-runs) → do_merge (`PUT /pulls/{n}/merge`) → burn_otp (DELETE файла) → `MergeGateOutput{merged, reason, merge_sha}`.
