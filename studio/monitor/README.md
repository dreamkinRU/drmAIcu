# studio/monitor — repo_monitor workflow (Mistral Workflows)

Мониторинг focus-репозитория (по умолчанию `dreamkinRU/drmAIcu`) каждые 2 минуты: открытые PR/issues, последние CI check-runs и workflow runs, дайджест в результате выполнения. Read-only по умолчанию (`post_comments=false`).

## Требования для unattended run
- Workspace secret **`github_token`** (lowercase) в Mistral Studio: fine-grained PAT, Repository access = only `dreamkinRU/drmAIcu`, permissions Read-only (Metadata, Pull requests, Issues, Checks, Actions). Без него — public-only режим.
- Деплой биндит secret в env: `GITHUB_TOKEN`.

## Локально
```bash
pip install -r requirements.txt -r requirements-dev.txt  # или pytest отдельно
python -m pytest tests -q
```

## Деплой (managed)
- Репо: `dreamkinRU/drmAIcu`, ветка `vibe/studio-monitor-a233a2`, build_directory `studio/monitor`, Dockerfile `Dockerfile`.
- Deployment name: `drmaicu-monitor`; secrets: `github_token` → env `GITHUB_TOKEN`.
- Расписание: `create_workflow_schedule` для workflow `repo_monitor`, interval `PT2M`, input `{owner: "dreamkinRU", post_comments: false}` (по умолчанию сканируется только `dreamkinRU/drmAIcu`; явный список — через `repos`).

## Поток данных
`snapshot_repo(owner/focus_repo)` → `build_digest` → `MonitorOutput.digest` (markdown); при `post_comments=true` и failed check на открытом PR — `comment_on_pr`.
