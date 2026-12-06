---
name: repo-status
version: 1.0.0
description: Read-only сводка состояния git-репозитория через Capability Gateway (repos.status / repos.log / repos.sync_preview)
author: drmAIcu
capabilities: [repos.status, repos.log, repos.sync_preview]
gate:
  - scope: ['*']
    checks: [branch-not-main, clean-worktree, no-divergence]
    ci: full
---

# repo-status

Сводка состояния локального репозитория для агента.

Правила:
- Вызывай capabilities ТОЛЬКО через Gateway: `repo-status.status` делегируется в `repos.status` (READ/auto), `repo-status.log` — в `repos.log`, `repo-status.sync_preview` — в `repos.sync_preview` (read-only preview, без изменений worktree).
- Прямых side-effects у скилла нет: никаких git-команд напрямую, только подтверждённые capabilities плагина repos.
- WRITE/CRITICAL-действия (add/commit/push/sync) скилл не выполняет — только читает состояние и preview.

Входные параметры валидируются по `tool.schema.json` при load и при каждом exec.
