# Merge gate + OTP issuer: merge a PR only after green required checks + one-time OTP.
# OTP state (sha256 hash + pr + exp) lives in a private-repo file; issue_otp mints it, merge_gate burns it after a successful merge.
# Secrets: MERGE_BOT_TOKEN only (fine-grained PAT with access to drmAIcu + the OTP-state repo, Contents RW + Pull requests RW).
import base64
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from pydantic import BaseModel, Field

import mistralai.workflows as workflows

GITHUB_API = "https://api.github.com"
DEFAULT_REPO = "dreamkinRU/drmAIcu"
OTP_STATE_REPO = "dreamkinRU/drmaicu-gate-state"
OTP_STATE_PATH = ".merge-gate/otp.json"
PENDING_PATH = ".merge-gate/pending.json"
PENDING_DIR = ".merge-gate/pending"
DEFAULT_TTL_MINUTES = 15


def _pending_filename(action: str) -> str:
    safe = re.sub(r"[^a-z0-9:._-]", "_", (action or "").strip().lower())[:100]
    return f"{PENDING_DIR}/{safe}.json"
# CI windows-only: ubuntu-раннеры отключены до явного решения владельца (см. docs/CHANGELOG.md CI-WINDOWS-ONLY,
# guard-тесты tests/test_ci_gate.py и tests/test_docs_hygiene.py запрещают ubuntu-latest в ci.yml).
REQUIRED_CHECKS = [
    "Change scope (CI-03 path-filter)",
    "Patch engine (pytest) — windows-latest — full",
    "Integration (pytest) — windows-latest",
    "E2E regression pack (R-174)",
    "OPS-01 smoke script parse (no run)",
    "Frontend (typecheck + build)",
]


class MergeGateInput(BaseModel):
    repo: str = DEFAULT_REPO
    pr: int = Field(ge=1)
    otp: str = ""
    action: str = ""  # e.g. "merge:262"; пустой = вывести из pr как "merge:<pr>"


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
    action: str = ""  # тот же action, что вешал запрос (например "merge:262"); пустой = "merge:<pr>"


class RegisterOtpOutput(BaseModel):
    ok: bool
    reason: str
    pr: int
    exp: str
    state_repo: str
    state_path: str


class RequestGateInput(BaseModel):
    action: str = Field(min_length=1)  # например "merge:262", "push:main", "delete:branch-x"
    pr: int = Field(default=0, ge=0)   # если action про PR
    note: str = ""


class RequestGateOutput(BaseModel):
    ok: bool
    reason: str
    action: str
    exp: str
    state_repo: str
    state_path: str


def _hash_otp(otp: str) -> str:
    return hashlib.sha256(otp.strip().encode()).hexdigest()


def _parse_exp(exp: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(exp).replace("Z", "+00:00"))
    except Exception:
        return None


def _otp_state_ok(state: Any, pr: int, otp: str, now: datetime, action: str = "") -> tuple[bool, str]:
    if not isinstance(state, dict):
        return False, "otp state unreadable"
    if state.get("pr") != pr:
        return False, f"OTP is bound to pr:{state.get('pr')} (expected pr:{pr})"
    if action:
        bound = state.get("action") or f"merge:{pr}"
        if bound != action:
            return False, f"OTP is bound to action:{bound} (expected {action})"
    exp_dt = _parse_exp(state.get("exp"))
    if exp_dt is None:
        return False, "otp state exp unparsable"
    if now >= exp_dt:
        return False, "otp expired"
    if not otp or state.get("hash") != _hash_otp(otp):
        return False, "otp mismatch"
    return True, "ok"


def _check_run_ok(cr: dict, label: str) -> tuple[bool, str]:
    if cr.get("status") != "completed":
        return False, f"check '{label}' not completed (status={cr.get('status')})"
    conclusion = cr.get("conclusion")
    if conclusion == "skipped":
        return True, "ok"
    if conclusion != "success":
        return False, f"check '{label}' conclusion={conclusion}"
    return True, "ok"


def _required_checks_ok(check_runs: list[dict], required: list[str]) -> tuple[bool, str]:
    by_name: dict[str, dict] = {}
    for cr in check_runs:
        name = cr.get("name")
        if name not in by_name or (cr.get("started_at") or "") >= (by_name[name].get("started_at") or ""):
            by_name[name] = cr
    missing = []
    for c in required:
        if c in by_name:
            ok, reason = _check_run_ok(by_name[c], c)
            if not ok:
                return False, reason
            continue
        if c.endswith(" — full"):
            base = c[: -len(" — full")]
            shards = [(n, cr) for n, cr in by_name.items() if n.startswith(base + " — shard ")]
            if not shards:
                missing.append(c)
                continue
            total = None
            nums = set()
            for n, _ in shards:
                m = re.search(r" — shard (\d+)/(\d+) — ", n)
                if m:
                    nums.add(int(m.group(1)))
                    total = int(m.group(2))
            if total is None or nums != set(range(1, total + 1)):
                missing.append(c + " (incomplete shards: %s)" % sorted(nums))
                continue
            for n, cr in shards:
                ok, reason = _check_run_ok(cr, n)
                if not ok:
                    return False, reason
            continue
        missing.append(c)
    if missing:
        return False, "missing required checks: " + ", ".join(missing)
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


async def _write_json_state(client, path: str, payload: dict, message: str) -> None:
    repo_info = await _get(client, f"/repos/{OTP_STATE_REPO}")
    branch = (repo_info.get("default_branch") if isinstance(repo_info, dict) else None) or "master"
    existing = await _get(client, f"/repos/{OTP_STATE_REPO}/contents/{path}", {"ref": branch})
    sha = existing.get("sha") if isinstance(existing, dict) else None
    body = {
        "message": message,
        "content": base64.b64encode(json.dumps(payload).encode()).decode(),
        "branch": branch,
    }
    if sha:
        body["sha"] = sha
    r = await client.put(f"/repos/{OTP_STATE_REPO}/contents/{path}", json=body)
    if r.status_code not in (200, 201):
        raise RuntimeError(f"cannot write {path}: HTTP {r.status_code} {r.text[:200]}")


@workflows.activity(name="request_gate")
async def request_gate(action: str, pr: int, note: str, ttl_minutes: int) -> dict:
    """Агент регистрирует pending gated-запрос (без секрета): владелец видит его через `otp_display.py pending`
    и выпускает OTP на СВОЁМ терминале под этот action."""
    if not (os.environ.get("MERGE_BOT_TOKEN") or "").strip():
        raise RuntimeError("MERGE_BOT_TOKEN missing")
    a = (action or "").strip()
    if not a or len(a) > 120:
        raise RuntimeError("action must be a non-empty string like merge:262 / push:main")
    now = datetime.now(timezone.utc)
    exp = now + timedelta(minutes=ttl_minutes)
    pending = {"action": a, "pr": pr, "note": note[:200], "requested_at": now.isoformat(), "exp": exp.isoformat()}
    async with _client() as c:
        # per-action файл (несколько агентов/PR одновременно) + pending.json как "последний" для совместимости
        await _write_json_state(c, _pending_filename(a), pending, "merge_gate: pending request")
        await _write_json_state(c, PENDING_PATH, pending, "merge_gate: pending request (latest)")
    return {"ok": True, "reason": "pending registered", "action": a, "exp": exp.isoformat(), "state_repo": OTP_STATE_REPO, "state_path": _pending_filename(a)}


@workflows.activity(name="register_otp_hash")
async def register_otp_hash(pr: int, otp_hash: str, ttl_minutes: int, action: str = "") -> dict:
    if not (os.environ.get("MERGE_BOT_TOKEN") or "").strip():
        raise RuntimeError("MERGE_BOT_TOKEN missing")
    h = (otp_hash or "").strip().lower()
    if len(h) != 64 or any(c not in "0123456789abcdef" for c in h):
        raise RuntimeError("otp_hash must be a 64-char sha256 hex digest of your locally generated OTP")
    now = datetime.now(timezone.utc)
    exp = now + timedelta(minutes=ttl_minutes)
    state = {"hash": h, "pr": pr, "exp": exp.isoformat(), "action": action or f"merge:{pr}"}
    async with _client() as c:
        await _write_otp_state(c, state)
    return {"ok": True, "reason": "registered", "pr": pr, "exp": exp.isoformat(), "state_repo": OTP_STATE_REPO, "state_path": OTP_STATE_PATH}


@workflows.activity(name="verify_gate")
async def verify_gate(repo: str, pr: int, otp: str, action: str = "") -> dict:
    if not (os.environ.get("MERGE_BOT_TOKEN") or "").strip():
        return {"ok": False, "reason": "MERGE_BOT_TOKEN missing"}
    async with _client() as c:
        state, _ = await _read_otp_state(c)
        ok, reason = _otp_state_ok(state, pr, otp, datetime.now(timezone.utc), action=action)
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
async def burn_otp(action: str = "") -> dict:
    async with _client() as c:
        repo_info = await _get(c, f"/repos/{OTP_STATE_REPO}")
        branch = (repo_info.get("default_branch") if isinstance(repo_info, dict) else None) or "master"
        f = await _get(c, f"/repos/{OTP_STATE_REPO}/contents/{OTP_STATE_PATH}", {"ref": branch})
        if not isinstance(f, dict) or not f.get("sha"):
            return {"burned": False, "reason": "otp state file not found"}
        r = await c.request("DELETE", f"/repos/{OTP_STATE_REPO}/contents/{OTP_STATE_PATH}", json={"message": "merge_gate: burn used otp", "sha": f["sha"], "branch": branch})
        # best-effort: снести и pending-запись этого action
        if action:
            pf = await _get(c, f"/repos/{OTP_STATE_REPO}/contents/{_pending_filename(action)}", {"ref": branch})
            if isinstance(pf, dict) and pf.get("sha"):
                await c.request("DELETE", f"/repos/{OTP_STATE_REPO}/contents/{_pending_filename(action)}", json={"message": "merge_gate: clear pending", "sha": pf["sha"], "branch": branch})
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
            out = await register_otp_hash(inp.pr, inp.otp_hash, inp.ttl_minutes, action=inp.action)
            return RegisterOtpOutput(**out)
        except Exception as e:
            return RegisterOtpOutput(ok=False, reason=f"register_otp failed: {e}", pr=inp.pr, exp="", state_repo=OTP_STATE_REPO, state_path=OTP_STATE_PATH)


@workflows.workflow.define(name="request_gate")
class RequestGateWorkflow:
    """Агент запрашивает gated-действие; в state-репо появляется pending-запись (только action/pr, без секрета).
    Владелец видит её через `otp_display.py pending` и выпускает OTP локально под этот action."""

    @workflows.workflow.entrypoint
    async def run(self, inp: RequestGateInput) -> RequestGateOutput:
        try:
            out = await request_gate(inp.action, inp.pr, inp.note, DEFAULT_TTL_MINUTES)
            return RequestGateOutput(ok=out["ok"], reason=out["reason"], action=out["action"], exp=out["exp"], state_repo=out["state_repo"], state_path=out["state_path"])
        except Exception as e:
            return RequestGateOutput(ok=False, reason=f"request_gate failed: {e}", action=inp.action, exp="", state_repo=OTP_STATE_REPO, state_path=PENDING_PATH)


@workflows.workflow.define(name="merge_gate")
class MergeGateWorkflow:
    @workflows.workflow.entrypoint
    async def run(self, inp: MergeGateInput) -> MergeGateOutput:
        try:
            action = inp.action or f"merge:{inp.pr}"
            v = await verify_gate(inp.repo, inp.pr, inp.otp, action=action)
            if not v.get("ok"):
                return MergeGateOutput(merged=False, reason=v.get("reason", "gate closed"), repo=inp.repo, pr=inp.pr)
            m = await do_merge(inp.repo, inp.pr)
            if m.get("merged"):
                await burn_otp(action)
            return MergeGateOutput(
                merged=bool(m.get("merged")),
                reason=m.get("reason", ""),
                repo=inp.repo,
                pr=inp.pr,
                merge_sha=m.get("sha"),
            )
        except Exception as e:
            return MergeGateOutput(merged=False, reason=f"error: {e}", repo=inp.repo, pr=inp.pr)
