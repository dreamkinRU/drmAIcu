# studio/monitor — repo_monitor workflow (Mistral Workflows)

Мониторинг всех репозиториев owner (по умолчанию `dreamkinRU`) каждые 2 минуты: открытые PR/issues, последние CI check-runs и workflow runs, дайджест в результате выполнения. Read-only по умолчанию (`post_comments=false`).

## Требования для unattended run
- Workspace secret **`github_token`** (lowercase) в Mistral Studio (PAT, scopes: `repo`, `read:org`, `actions:read`). Без него — public-only режим.
- Деплой биндит secret в env: `GITHUB_TOKEN`.

## Локально
```bash
pip install -r requirements.txt -r requirements-dev.txt  # или pytest отдельно
python -m pytest tests -q
```

## Деплой (managed)
- Репо: `dreamkinRU/drmAIcu`, ветка `vibe/studio-monitor-a233a2`, build_directory `studio/monitor`, Dockerfile `Dockerfile`.
- Deployment name: `drmaicu-monitor`; secrets: `github_token` → env `GITHUB_TOKEN`.
- Расписание: `create_workflow_schedule` для workflow `repo_monitor`, interval `PT2M`, input `{owner: "dreamkinRU", max_repos: 25, post_comments: false}`.

## Поток данных
`list_repos` → `snapshot_repo` (per repo) → `build_digest` → `MonitorOutput.digest` (markdown); при `post_comments=true` и failed check на открытом PR — `comment_on_pr`.
