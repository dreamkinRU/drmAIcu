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

## Action gate: OTP на экране владельца для серьёзных действий (push/commit/merge/delete)
Утилита владельца `tools/otp_display.py` генерирует код **локально** и показывает его крупно в терминале (твой монитор). В state-репо и в Studio уходит только sha256.

```bash
python tools/otp_display.py issue --action merge:236 --ttl 15 --register   # код на экране, хеш в state-репо
python tools/otp_display.py show                                          # повторить код на экране
python tools/otp_display.py clear                                         # стереть локальный кэш
```

Агент при серьёзном действии (push/commit/merge/delete) запрашивает код в чате; владелец вводит его с экрана. Проверка — workflow `verify_otp {action, otp}`: сверка sha256 + action + TTL, затем burn (single-use). Без валидного кода действие не выполняется.

## Локально
```bash
pip install -r requirements.txt
python -m pytest tests -q
```

## Поток данных
`register_otp`: register_otp_hash (валидация sha256-hex + запись hash в приватный репо) → `RegisterOtpOutput{ok,...}` — секрета нет ни в одном поле.
`issue_otp` (deprecated): возвращает только note, без секрета.
`merge_gate`: verify_gate (MERGE_BOT_TOKEN + чтение otp-state + PR state + check-runs) → do_merge (`PUT /pulls/{n}/merge`) → burn_otp (DELETE файла) → `MergeGateOutput{merged, reason, merge_sha}`.
