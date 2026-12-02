# studio/merge_gate — merge_gate + issue_otp (Mistral Workflows)

Merge PR в `main` только после: все required CI checks green + одноразовый OTP. OTP выпускается workflow `issue_otp` и хранится как sha256-хеш (+pr +exp) в выделенном приватном репо `dreamkinRU/drmaicu-gate-state` (файл `.merge-gate/otp.json`; `dreamkinRU/dreamkin` archived и read-only, туда писать нельзя); `merge_gate` сверяет хеш, удаляет файл после успешного merge (single-use). Fail-closed везде. Ruleset на `main` дополнительно блокирует прямой push и merge без green checks.

## Секреты (workspace, owner-only)
- **`merge_bot_token`** — fine-grained PAT: Repository access = **Only select repositories: `dreamkinRU/drmAIcu` + `dreamkinRU/drmaicu-gate-state`**; Repository permissions: **Contents: Read and write**, **Pull requests: Read and write** (Checks: Read если доступен); expiration 30–90 дней. → env `MERGE_BOT_TOKEN`. Секрет `MERGE_OTP` больше не нужен (можно отвязать от деплоя).

## Деплой (managed, hardened)
- Deployment `drmaicu-merge-gate`, `hardened=true`, build_directory `studio/merge_gate`; биндинг только `merge_bot_token` → `MERGE_BOT_TOKEN`.

## Flow наката merge (owner-only OTP, без redeploy)
OTP генерируется **локально владельцем** и не проходит через result выполнения, видимый всему workspace:
1. На своей машине: `OTP=$(python -c "import secrets;print(secrets.token_hex(32))")` → `HASH=$(printf '%s' "$OTP" | sha256sum | cut -d' ' -f1)`.
2. `execute_workflow(workflow_identifier="register_otp", deployment_name="drmaicu-merge-gate", input={"pr": 226, "otp_hash": "<sha256 hex>", "ttl_minutes": 15})` → в state-репо пишется только хеш; в result секрета нет (`{ok, pr, exp, ...}`).
3. `execute_workflow(workflow_identifier="merge_gate", deployment_name="drmaicu-merge-gate", input={"repo": "dreamkinRU/drmAIcu", "pr": 226, "otp": "<OTP>"})` → `{merged: true, merge_sha}`; OTP-файл удаляется (single-use). Этот шаг запускайте из личного окружения/API-токена, а не из общего UI — input выполнения виден в workspace.

Старый `issue_otp` **deprecated**: он больше не выпускает и не возвращает секрет (output без поля `otp`), чтобы код не утекал через видимый всем result.

Негатив: wrong/expired OTP, другой pr, закрытый PR, red checks → `{merged: false, reason}`.

## Agent-initiated gated actions (request_gate + OTP в чате владельца)
Цель: агент доходит до действия «только владелец», регистрирует запрос и просит OTP; владелец генерирует код локально и вводит его в чат — агент вызывает `merge_gate` сам. OTP остаётся single-use/TTL/bound-to-action; в state-репо и result — только sha256.

1. Агент: `execute_workflow("request_gate", deployment_name="drmaicu-merge-gate", input={"action": "merge:262", "pr": 262, "note": "..."})` → в state-репо `.merge-gate/pending.json` появляется pending-запись (без секрета).
2. Владелец локально: `python tools/otp_display.py pending` → видит action/pr; затем `python tools/otp_display.py issue --action "merge:262" --register` (или через `register_otp` workflow с sha256) — код печатается только на его экране.
3. Владелец вводит OTP в чат агенту. Агент: `execute_workflow("merge_gate", ..., input={"repo": "dreamkinRU/drmAIcu", "pr": 262, "action": "merge:262", "otp": "<OTP>"})`.
4. Gate сверяет hash + pr + **action** (`merge:262` ≠ `push:main` → отказ), green checks, PR open/not-draft → merge → burn OTP.

Область: любые мутирующие действия (merge/push/delete/PR) — action-строка везде одна и та же; новые gated-workflow получают тот же `verify_gate(action=...)`.

## Локально
```bash
pip install -r requirements.txt
python -m pytest tests -q
```

## Поток данных
`register_otp`: register_otp_hash (валидация sha256-hex + запись hash в приватный репо) → `RegisterOtpOutput{ok,...}` — секрета нет ни в одном поле.
`issue_otp` (deprecated): возвращает только note, без секрета.
`merge_gate`: verify_gate (MERGE_BOT_TOKEN + чтение otp-state + PR state + check-runs) → do_merge (`PUT /pulls/{n}/merge`) → burn_otp (DELETE файла) → `MergeGateOutput{merged, reason, merge_sha}`.
