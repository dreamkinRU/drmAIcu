# Merge gate: merges a PR only after owner approval + green required checks + one-time OTP from workspace secret MERGE_OTP.
# Secrets: MERGE_BOT_TOKEN (fine-grained PAT, only drmAIcu, Pull requests read/write + Checks read), MERGE_OTP (format pr:<n>:<hex>, owner-rotated after each merge).
import hmac
import os
from typing import Any, Optional

from pydantic import BaseModel, Field

import mistralai.workflows as workflows

GITHUB_API = "https://api.github.com"
OWNER_LOGIN = "dreamkinRU"
OWNER_ID = 12631738
DEFAULT_REPO = "dreamkinRU/drmAIcu"
REQUIRED_CHECKS = [
    "Change scope (CI-03 path-filter)",
    "Patch engine (pytest) — ubuntu-latest — full",
    "Patch engine (pytest) — windows-latest — full",
    "Integration (pytest) — ubuntu-latest",
    "Integration (pytest) — windows-latest",
    "E2E regression pack (R-174)",
    "OPS-01 smoke script parse (no run)",
    "Frontend (typecheck + build)",
]


class MergeGateInput(BaseModel):
    repo: str = DEFAULT_REPO
    pr: int = Field(ge=1)
    otp: str = ""


class MergeGateOutput(BaseModel):
    merged: bool
    reason: str
    repo: str
    pr: int
    merge_sha: Optional[str] = None
    approver: Optional[str] = None


def _parse_otp_secret(secret: str, pr: int, otp: str) -> tuple[bool, str]:
    secret = (secret or "").strip()
    if not secret:
        return False, "MERGE_OTP secret is empty (owner must set pr:<n>:<hex>)"
    if not otp:
        return False, "otp input is empty"
    parts = secret.split(":")
    if len(parts) != 3 or parts[0] != "pr" or parts[1] != str(pr):
        return False, f"MERGE_OTP is bound to another pr (expected pr:{pr})"
    if not hmac.compare_digest(parts[2], otp.strip()):
        return False, "otp mismatch"
    return True, "ok"


def _latest_owner_review(reviews: list[dict]) -> Optional[dict]:
    owner_reviews = [r for r in reviews if (r.get("user") or {}).get("id") == OWNER_ID]
    if not owner_reviews:
        return None
    return owner_reviews[-1]


def _required_checks_ok(check_runs: list[dict], required: list[str]) -> tuple[bool, str]:
    by_name: dict[str, dict] = {}
    for cr in check_runs:
        name = cr.get("name")
        if name not in by_name or (cr.get("started_at") or "") >= (by_name[name].get("started_at") or ""):
            by_name[name] = cr
    missing = [c for c in required if c not in by_name]
    if missing:
        return False, "missing required checks: " + ", ".join(missing)
    for c in required:
        cr = by_name[c]
        if cr.get("status") != "completed":
            return False, f"check '{c}' not completed (status={cr.get('status')})"
        conclusion = cr.get("conclusion")
        if conclusion == "skipped":
            continue
        if conclusion != "success":
            return False, f"check '{c}' conclusion={conclusion}"
    return True, "ok"


def _client():
    import httpx
    token = (os.environ.get("MERGE_BOT_TOKEN") or "").strip()
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "drmaicu-merge-gate",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.AsyncClient(base_url=GITHUB_API, headers=headers, timeout=20.0, follow_redirects=True)


async def _get(client, path: str, params: Optional[dict] = None) -> Any:
    r = await client.get(path, params=params or {})
    if r.status_code >= 400:
        return {"__error__": r.status_code, "__body__": r.text[:300]}
    return r.json()


@workflows.activity(name="verify_gate")
async def verify_gate(repo: str, pr: int, otp: str) -> dict:
    if not (os.environ.get("MERGE_BOT_TOKEN") or "").strip():
        return {"ok": False, "reason": "MERGE_BOT_TOKEN missing"}
    ok, reason = _parse_otp_secret(os.environ.get("MERGE_OTP") or "", pr, otp)
    if not ok:
        return {"ok": False, "reason": reason}
    async with _client() as c:
        pull = await _get(c, f"/repos/{repo}/pulls/{pr}")
        if not isinstance(pull, dict) or "number" not in pull:
            return {"ok": False, "reason": f"cannot read PR #{pr}: {pull}"}
        if pull.get("state") != "open":
            return {"ok": False, "reason": f"PR #{pr} state={pull.get('state')}"}
        if pull.get("draft"):
            return {"ok": False, "reason": f"PR #{pr} is draft"}
        head_sha = ((pull.get("head") or {}).get("sha")) or ""
        reviews = await _get(c, f"/repos/{repo}/pulls/{pr}/reviews", {"per_page": 100})
        if not isinstance(reviews, list):
            return {"ok": False, "reason": f"cannot read reviews: {reviews}"}
        latest = _latest_owner_review(reviews)
        if not latest:
            return {"ok": False, "reason": "no review from owner " + OWNER_LOGIN}
        if latest.get("state") != "APPROVED":
            return {"ok": False, "reason": f"latest owner review state={latest.get('state')}"}
        checks = await _get(c, f"/repos/{repo}/commits/{head_sha}/check-runs", {"per_page": 100})
        check_runs = checks.get("check_runs", []) if isinstance(checks, dict) else []
        ok, reason = _required_checks_ok(check_runs, REQUIRED_CHECKS)
        if not ok:
            return {"ok": False, "reason": reason}
    return {"ok": True, "reason": "ok", "head_sha": head_sha, "approver": OWNER_LOGIN}


@workflows.activity(name="do_merge")
async def do_merge(repo: str, pr: int) -> dict:
    async with _client() as c:
        r = await c.put(f"/repos/{repo}/pulls/{pr}/merge", json={"merge_method": "merge", "commit_title": f"Merge PR #{pr} (merge_gate)"})
    if r.status_code == 200:
        data = r.json()
        return {"merged": True, "sha": data.get("sha"), "reason": "merged"}
    return {"merged": False, "sha": None, "reason": f"merge refused: HTTP {r.status_code} {r.text[:300]}"}


@workflows.workflow.define(name="merge_gate")
class MergeGateWorkflow:
    @workflows.workflow.entrypoint
    async def run(self, inp: MergeGateInput) -> MergeGateOutput:
        try:
            v = await verify_gate(inp.repo, inp.pr, inp.otp)
            if not v.get("ok"):
                return MergeGateOutput(merged=False, reason=v.get("reason", "gate closed"), repo=inp.repo, pr=inp.pr)
            m = await do_merge(inp.repo, inp.pr)
            return MergeGateOutput(
                merged=bool(m.get("merged")),
                reason=m.get("reason", ""),
                repo=inp.repo,
                pr=inp.pr,
                merge_sha=m.get("sha"),
                approver=v.get("approver"),
            )
        except Exception as e:
            return MergeGateOutput(merged=False, reason=f"error: {e}", repo=inp.repo, pr=inp.pr)
