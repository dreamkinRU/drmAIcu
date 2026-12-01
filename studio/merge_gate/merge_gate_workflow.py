# Merge gate + OTP issuer: merge a PR only after green required checks + one-time OTP.
# OTP state (sha256 hash + pr + exp) lives in a private-repo file; issue_otp mints it, merge_gate burns it after a successful merge.
# Secrets: MERGE_BOT_TOKEN only (fine-grained PAT with access to drmAIcu + the OTP-state repo, Contents RW + Pull requests RW).
import base64
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from pydantic import BaseModel, Field

import mistralai.workflows as workflows

GITHUB_API = "https://api.github.com"
DEFAULT_REPO = "dreamkinRU/drmAIcu"
OTP_STATE_REPO = "dreamkinRU/drmaicu-gate-state"
OTP_STATE_PATH = ".merge-gate/otp.json"
DEFAULT_TTL_MINUTES = 15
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


class IssueOtpInput(BaseModel):
    pr: int = Field(ge=1)
    ttl_minutes: int = Field(default=DEFAULT_TTL_MINUTES, ge=1, le=1440)


class IssueOtpOutput(BaseModel):
    # DEPRECATED: секрет больше НЕ возвращается в result (видно всем в workspace).
    # Используйте register_otp: владелец генерирует OTP локально и присылает только sha256.
    note: str
    pr: int
    exp: str
    state_repo: str
    state_path: str


class RegisterOtpInput(BaseModel):
    pr: int = Field(ge=1)
    otp_hash: str = ""  # sha256 hex от OTP, сгенерированного локально владельцем
    ttl_minutes: int = Field(default=DEFAULT_TTL_MINUTES, ge=1, le=1440)
    action: str = "merge"  # например "merge:236" или "push:vibe/foo"


class RegisterOtpOutput(BaseModel):
    ok: bool
    reason: str
    pr: int
    exp: str
    state_repo: str
    state_path: str


class VerifyOtpInput(BaseModel):
    action: str = "merge"
    otp: str = ""


class VerifyOtpOutput(BaseModel):
    ok: bool
    reason: str
    action: str


def _hash_otp(otp: str) -> str:
    return hashlib.sha256(otp.strip().encode()).hexdigest()


def _parse_exp(exp: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(exp).replace("Z", "+00:00"))
    except Exception:
        return None


def _otp_state_ok(state: Any, pr: int, otp: str, now: datetime, action: Optional[str] = None) -> tuple[bool, str]:
    if not isinstance(state, dict):
        return False, "otp state unreadable"
    if state.get("pr") != pr:
        return False, f"OTP is bound to pr:{state.get('pr')} (expected pr:{pr})"
    if action is not None and state.get("action", "merge") != action:
        return False, f"OTP is bound to action:{state.get('action')} (expected action:{action})"
    exp_dt = _parse_exp(state.get("exp"))
    if exp_dt is None:
        return False, "otp state exp unparsable"
    if now >= exp_dt:
        return False, "otp expired"
    if not otp or state.get("hash") != _hash_otp(otp):
        return False, "otp mismatch"
    return True, "ok"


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


async def _read_otp_state(client) -> tuple[Optional[dict], Optional[str]]:
    repo_info = await _get(client, f"/repos/{OTP_STATE_REPO}")
    if not isinstance(repo_info, dict) or "default_branch" not in repo_info:
        return None, None
    branch = repo_info["default_branch"]
    f = await _get(client, f"/repos/{OTP_STATE_REPO}/contents/{OTP_STATE_PATH}", {"ref": branch})
    if not isinstance(f, dict) or "content" not in f:
        return None, None
    try:
        state = json.loads(base64.b64decode(f["content"]).decode())
    except Exception:
        return None, None
    return state, f.get("sha")


async def _write_otp_state(client, state: dict) -> None:
    repo_info = await _get(client, f"/repos/{OTP_STATE_REPO}")
    branch = (repo_info.get("default_branch") if isinstance(repo_info, dict) else None) or "master"
    existing = await _get(client, f"/repos/{OTP_STATE_REPO}/contents/{OTP_STATE_PATH}", {"ref": branch})
    sha = existing.get("sha") if isinstance(existing, dict) else None
    body = {
        "message": "merge_gate: issue otp",
        "content": base64.b64encode(json.dumps(state).encode()).decode(),
        "branch": branch,
    }
    if sha:
        body["sha"] = sha
    r = await client.put(f"/repos/{OTP_STATE_REPO}/contents/{OTP_STATE_PATH}", json=body)
    if r.status_code not in (200, 201):
        raise RuntimeError(f"cannot write otp state: HTTP {r.status_code} {r.text[:200]}")


@workflows.activity(name="mint_otp")
async def mint_otp(pr: int, ttl_minutes: int) -> dict:
    # DEPRECATED: генерация секрета на стороне сервиса больше не используется —
    # секрет не должен попадать в result выполнения (его видит весь workspace).
    raise RuntimeError("issue_otp is deprecated: generate OTP locally and use register_otp with its sha256 hash")


@workflows.activity(name="register_otp_hash")
async def register_otp_hash(pr: int, otp_hash: str, ttl_minutes: int, action: str = "merge") -> dict:
    if not (os.environ.get("MERGE_BOT_TOKEN") or "").strip():
        raise RuntimeError("MERGE_BOT_TOKEN missing")
    h = (otp_hash or "").strip().lower()
    if len(h) != 64 or any(c not in "0123456789abcdef" for c in h):
        raise RuntimeError("otp_hash must be a 64-char sha256 hex digest of your locally generated OTP")
    now = datetime.now(timezone.utc)
    exp = now + timedelta(minutes=ttl_minutes)
    state = {"hash": h, "pr": pr, "exp": exp.isoformat(), "action": action or "merge"}
    async with _client() as c:
        await _write_otp_state(c, state)
    return {"ok": True, "reason": "registered", "pr": pr, "exp": exp.isoformat(), "state_repo": OTP_STATE_REPO, "state_path": OTP_STATE_PATH}


@workflows.activity(name="verify_otp")
async def verify_otp(action: str, otp: str) -> dict:
    """Gate for serious agent actions (push/commit/merge/delete): hash + action + TTL match, then burn (single-use)."""
    if not (os.environ.get("MERGE_BOT_TOKEN") or "").strip():
        return {"ok": False, "reason": "MERGE_BOT_TOKEN missing"}
    now = datetime.now(timezone.utc)
    async with _client() as c:
        state, _ = await _read_otp_state(c)
        pr = state.get("pr") if isinstance(state, dict) else None
        ok, reason = _otp_state_ok(state, pr if isinstance(pr, int) else 0, otp, now, action=action)
        if not ok:
            return {"ok": False, "reason": reason}
        await burn_otp()
    return {"ok": True, "reason": "ok and burned"}


@workflows.activity(name="verify_gate")
async def verify_gate(repo: str, pr: int, otp: str) -> dict:
    if not (os.environ.get("MERGE_BOT_TOKEN") or "").strip():
        return {"ok": False, "reason": "MERGE_BOT_TOKEN missing"}
    async with _client() as c:
        state, _ = await _read_otp_state(c)
        ok, reason = _otp_state_ok(state, pr, otp, datetime.now(timezone.utc))
        if not ok:
            return {"ok": False, "reason": reason}
        pull = await _get(c, f"/repos/{repo}/pulls/{pr}")
        if not isinstance(pull, dict) or "number" not in pull:
            return {"ok": False, "reason": f"cannot read PR #{pr}: {pull}"}
        if pull.get("state") != "open":
            return {"ok": False, "reason": f"PR #{pr} state={pull.get('state')}"}
        if pull.get("draft"):
            return {"ok": False, "reason": f"PR #{pr} is draft"}
        head_sha = ((pull.get("head") or {}).get("sha")) or ""
        checks = await _get(c, f"/repos/{repo}/commits/{head_sha}/check-runs", {"per_page": 100})
        check_runs = checks.get("check_runs", []) if isinstance(checks, dict) else []
        ok, reason = _required_checks_ok(check_runs, REQUIRED_CHECKS)
        if not ok:
            return {"ok": False, "reason": reason}
    return {"ok": True, "reason": "ok", "head_sha": head_sha}


@workflows.activity(name="do_merge")
async def do_merge(repo: str, pr: int) -> dict:
    async with _client() as c:
        r = await c.put(f"/repos/{repo}/pulls/{pr}/merge", json={"merge_method": "merge", "commit_title": f"Merge PR #{pr} (merge_gate)"})
    if r.status_code == 200:
        data = r.json()
        return {"merged": True, "sha": data.get("sha"), "reason": "merged"}
    return {"merged": False, "sha": None, "reason": f"merge refused: HTTP {r.status_code} {r.text[:300]}"}


@workflows.activity(name="burn_otp")
async def burn_otp() -> dict:
    async with _client() as c:
        repo_info = await _get(c, f"/repos/{OTP_STATE_REPO}")
        branch = (repo_info.get("default_branch") if isinstance(repo_info, dict) else None) or "master"
        f = await _get(c, f"/repos/{OTP_STATE_REPO}/contents/{OTP_STATE_PATH}", {"ref": branch})
        if not isinstance(f, dict) or not f.get("sha"):
            return {"burned": False, "reason": "otp state file not found"}
        r = await c.request("DELETE", f"/repos/{OTP_STATE_REPO}/contents/{OTP_STATE_PATH}", json={"message": "merge_gate: burn used otp", "sha": f["sha"], "branch": branch})
    return {"burned": r.status_code == 200, "reason": f"HTTP {r.status_code}"}


@workflows.workflow.define(name="issue_otp")
class IssueOtpWorkflow:
    @workflows.workflow.entrypoint
    async def run(self, inp: IssueOtpInput) -> IssueOtpOutput:
        # Секрет не выпускается и не возвращается: только напоминание о новом flow.
        return IssueOtpOutput(
            note="deprecated: generate OTP locally (e.g. `python -c \"import secrets;print(secrets.token_hex(32))\"`), register sha256(OTP) via register_otp, then call merge_gate with the OTP itself",
            pr=inp.pr,
            exp="",
            state_repo=OTP_STATE_REPO,
            state_path=OTP_STATE_PATH,
        )


@workflows.workflow.define(name="register_otp")
class RegisterOtpWorkflow:
    @workflows.workflow.entrypoint
    async def run(self, inp: RegisterOtpInput) -> RegisterOtpOutput:
        try:
            out = await register_otp_hash(inp.pr, inp.otp_hash, inp.ttl_minutes, inp.action)
            return RegisterOtpOutput(**out)
        except Exception as e:
            return RegisterOtpOutput(ok=False, reason=f"register_otp failed: {e}", pr=inp.pr, exp="", state_repo=OTP_STATE_REPO, state_path=OTP_STATE_PATH)


@workflows.workflow.define(name="verify_otp")
class VerifyOtpWorkflow:
    @workflows.workflow.entrypoint
    async def run(self, inp: VerifyOtpInput) -> VerifyOtpOutput:
        try:
            v = await verify_otp(inp.action, inp.otp)
            return VerifyOtpOutput(ok=bool(v.get("ok")), reason=str(v.get("reason", "")), action=inp.action)
        except Exception as e:
            return VerifyOtpOutput(ok=False, reason=f"error: {e}", action=inp.action)


@workflows.workflow.define(name="merge_gate")
class MergeGateWorkflow:
    @workflows.workflow.entrypoint
    async def run(self, inp: MergeGateInput) -> MergeGateOutput:
        try:
            v = await verify_gate(inp.repo, inp.pr, inp.otp)
            if not v.get("ok"):
                return MergeGateOutput(merged=False, reason=v.get("reason", "gate closed"), repo=inp.repo, pr=inp.pr)
            m = await do_merge(inp.repo, inp.pr)
            if m.get("merged"):
                await burn_otp()
            return MergeGateOutput(
                merged=bool(m.get("merged")),
                reason=m.get("reason", ""),
                repo=inp.repo,
                pr=inp.pr,
                merge_sha=m.get("sha"),
            )
        except Exception as e:
            return MergeGateOutput(merged=False, reason=f"error: {e}", repo=inp.repo, pr=inp.pr)
