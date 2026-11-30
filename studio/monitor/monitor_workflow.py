# studio/monitor — repo_monitor workflow: каждые N минут собирает дайджест по всем репо owner (GitHub REST API).
# Unattended run: читает workspace secret GITHUB_TOKEN (env). Без токена — public-only режим с пометкой.
import os
from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel, Field

import mistralai.workflows as workflows

GITHUB_API = "https://api.github.com"
DEFAULT_OWNER = "dreamkinRU"
FOCUS_REPO = "drmAIcu"
FOCUS_PRS = [196]
FOCUS_ISSUES = [197, 198, 199, 200, 201, 202, 203, 204, 205, 206]


class MonitorInput(BaseModel):
    owner: str = DEFAULT_OWNER
    max_repos: int = Field(default=25, ge=1, le=100)
    focus_repo: str = FOCUS_REPO
    post_comments: bool = False  # безопасный дефолт: read-only, без комментариев в GitHub


class MonitorOutput(BaseModel):
    generated_at: str
    authenticated: bool
    repos_scanned: int
    open_prs: int
    open_issues: int
    failed_checks: list[str]
    digest: str


def _client():
    import httpx  # локальный импорт: workflow-sandbox запрещает сетевые импорты на уровне модуля
    token = (os.environ.get("GITHUB_TOKEN") or "").strip()
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "drmaicu-repo-monitor",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.AsyncClient(base_url=GITHUB_API, headers=headers, timeout=20.0, follow_redirects=True)


async def _get(client, path: str, params: Optional[dict] = None) -> Any:
    r = await client.get(path, params=params or {})
    if r.status_code == 403 and "rate limit" in r.text.lower():
        return {"__rate_limited__": True}
    if r.status_code >= 400:
        return {"__error__": r.status_code}
    return r.json()


@workflows.activity(name="list_repos")
async def list_repos(owner: str, max_repos: int) -> list[dict]:
    async with _client() as c:
        data = await _get(c, f"/users/{owner}/repos", {"per_page": 100, "sort": "pushed", "direction": "desc", "type": "all"})
    if not isinstance(data, list):
        return []
    out = []
    for r in data[:max_repos]:
        out.append({
            "full_name": r.get("full_name", ""),
            "default_branch": r.get("default_branch") or "main",
            "private": bool(r.get("private")),
            "pushed_at": r.get("pushed_at") or "",
        })
    return out


@workflows.activity(name="snapshot_repo")
async def snapshot_repo(full_name: str) -> dict:
    out: dict[str, Any] = {"repo": full_name, "prs": [], "issues": [], "checks": [], "runs": [], "error": None}
    async with _client() as c:
        repo = await _get(c, f"/repos/{full_name}")
        if not isinstance(repo, dict) or "full_name" not in repo:
            out["error"] = "repo fetch failed"
            return out
        branch = repo.get("default_branch") or "main"
        pulls = await _get(c, f"/repos/{full_name}/pulls", {"state": "open", "per_page": 20})
        issues_raw = await _get(c, f"/repos/{full_name}/issues", {"state": "open", "per_page": 20})
        checks = await _get(c, f"/repos/{full_name}/commits/{branch}/check-runs", {"per_page": 10})
        runs = await _get(c, f"/repos/{full_name}/actions/runs", {"per_page": 5})
        if isinstance(pulls, list):
            out["prs"] = [{"number": p.get("number"), "title": p.get("title"), "head": (p.get("head") or {}).get("ref"), "draft": p.get("draft")} for p in pulls]
        issues = [i for i in (issues_raw if isinstance(issues_raw, list) else []) if "pull_request" not in i]
        out["issues"] = [{"number": i.get("number"), "title": i.get("title"), "labels": [l.get("name") for l in i.get("labels", []) if isinstance(l, dict)]} for i in issues]
        if isinstance(checks, dict) and isinstance(checks.get("check_runs"), list):
            out["checks"] = [{"name": cr.get("name"), "status": cr.get("status"), "conclusion": cr.get("conclusion"), "url": cr.get("html_url")} for cr in checks["check_runs"]]
        if isinstance(runs, dict) and isinstance(runs.get("workflow_runs"), list):
            out["runs"] = [{"name": r.get("name"), "status": r.get("status"), "conclusion": r.get("conclusion"), "branch": r.get("head_branch")} for r in runs["workflow_runs"]]
    return out


def _render_digest(snapshots: list[dict], focus_repo: str, focus_prs: list[int], focus_issues: list[int], generated_at: str, authenticated: bool) -> tuple[str, int, int, list[str]]:
    lines = [f"# Repo monitor digest — {generated_at} (authenticated={authenticated})", ""]
    total_prs = 0
    total_issues = 0
    failed: list[str] = []
    for s in snapshots:
        repo = s["repo"]
        prs = s.get("prs", [])
        issues = s.get("issues", [])
        total_prs += len(prs)
        total_issues += len(issues)
        failed_here = [c for c in s.get("checks", []) if c.get("conclusion") in ("failure", "cancelled", "timed_out") and c.get("status") == "completed"]
        for c in failed_here:
            failed.append(f"{repo}: check '{c.get('name')}' = {c.get('conclusion')}")
        focus = " ⭐" if repo.split("/")[-1] == focus_repo else ""
        lines.append(f"## {repo}{focus} — {len(prs)} open PR, {len(issues)} open issues")
        for p in prs:
            mark = " (focus)" if p.get("number") in focus_prs else ""
            draft = " [draft]" if p.get("draft") else ""
            lines.append(f"- PR #{p.get('number')}{draft}{mark}: {p.get('title')} (`{p.get('head')}`)")
        for i in issues:
            mark = " (focus)" if i.get("number") in focus_issues else ""
            labels = ",".join(i.get("labels") or [])
            lines.append(f"- issue #{i.get('number')}{mark}: {i.get('title')} [{labels}]")
        for r in s.get("runs", [])[:3]:
            lines.append(f"- run: {r.get('name')} on `{r.get('branch')}` → {r.get('status')}/{r.get('conclusion')}")
        for c in failed_here:
            lines.append(f"- ⚠ check FAILED: {c.get('name')} ({c.get('url')})")
        lines.append("")
    digest = "\n".join(lines)
    return digest, total_prs, total_issues, failed


@workflows.activity(name="build_digest")
async def build_digest(snapshots: list[dict], focus_repo: str, focus_prs: list[int], focus_issues: list[int]) -> dict:
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    authenticated = bool((os.environ.get("GITHUB_TOKEN") or "").strip())
    digest, total_prs, total_issues, failed = _render_digest(snapshots, focus_repo, focus_prs, focus_issues, generated_at, authenticated)
    return {
        "generated_at": generated_at,
        "authenticated": authenticated,
        "repos_scanned": len(snapshots),
        "open_prs": total_prs,
        "open_issues": total_issues,
        "failed_checks": failed,
        "digest": digest,
    }


@workflows.activity(name="comment_on_pr")
async def comment_on_pr(full_name: str, pr_number: int, body: str) -> bool:
    token = (os.environ.get("GITHUB_TOKEN") or "").strip()
    if not token:
        return False
    async with _client() as c:
        r = await c.post(f"/repos/{full_name}/issues/{pr_number}/comments", json={"body": body})
        return r.status_code in (200, 201)


@workflows.workflow.define(name="repo_monitor")
class RepoMonitorWorkflow:
    @workflows.workflow.entrypoint
    async def run(self, inp: MonitorInput) -> MonitorOutput:
        repos = await list_repos(inp.owner, inp.max_repos)
        snapshots = []
        for r in repos:
            snapshots.append(await snapshot_repo(r["full_name"]))
        built = await build_digest(snapshots, inp.focus_repo, FOCUS_PRS, FOCUS_ISSUES)
        if inp.post_comments:
            for s in snapshots:
                for p in s.get("prs", []):
                    failed_here = [c for c in s.get("checks", []) if c.get("conclusion") in ("failure", "cancelled", "timed_out") and c.get("status") == "completed"]
                    if failed_here:
                        body = "repo_monitor: CI check failed: " + ", ".join(f"{c.get('name')}={c.get('conclusion')}" for c in failed_here)
                        await comment_on_pr(s["repo"], p.get("number"), body)
        return MonitorOutput(**built)
