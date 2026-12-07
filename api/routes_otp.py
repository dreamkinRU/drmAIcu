# -*- coding: utf-8 -*-
"""OTP badge (issue #241 follow-up, PR #246 action gate): read-only endpoint для шапки UI.

GET /api/otp/current читает локальный кэш владельца (~/.drmaicu-otp.json, тот же файл,
что пишет tools/otp_display.py) и отдаёт активный одноразовый код для показа в шапке.
Секрет виден только на локальной машине владельца; в state-репо/Studio — только sha256.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/otp", tags=["otp"])

CACHE = os.path.expanduser("~/.drmaicu-otp.json")


def _read_active():
    try:
        with open(CACHE, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None
    exp = str(data.get("exp") or "")
    try:
        exp_dt = datetime.fromisoformat(exp.replace("Z", "+00:00"))
    except Exception:
        return None
    if datetime.now(timezone.utc) >= exp_dt:
        return None
    return data


@router.get("/current")
async def otp_current():
    # Plaintext OTP is NEVER returned here — the header badge shows status only;
    # the code itself is visible only in the bell popover / owner terminal.
    data = _read_active()
    if not data:
        return {"success": True, "active": False, "action": None, "exp": None}
    return {
        "success": True,
        "active": True,
        "action": data.get("action"),
        "exp": data.get("exp"),
    }


# --- Pending gated requests (request_gate workflow writes .merge-gate/pending/<action>.json) ---
# Read-only list NEVER contains the OTP itself — only action/pr/note/exp metadata from the state repo.
STATE_REPO = "dreamkinRU/drmaicu-gate-state"
PENDING_DIR = ".merge-gate/pending"
_ACTION_RE = re.compile(r"[a-z0-9:._-]{1,120}")

from .routes_updates import _check_local_browser_request  # noqa: E402

BASE = Path(__file__).resolve().parent.parent


_LAST_GH_ERROR = {"code": None, "stderr": ""}


def _gh_api_json(args, timeout=15):
    gh = shutil.which("gh")
    if not gh:
        _LAST_GH_ERROR["code"] = "gh_not_found"
        _LAST_GH_ERROR["stderr"] = "gh not in PATH of the panel process"
        return None
    try:
        proc = subprocess.run([gh, "api"] + args, cwd=str(BASE), capture_output=True, text=True, timeout=timeout, shell=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        _LAST_GH_ERROR["code"] = "gh_spawn_failed"
        _LAST_GH_ERROR["stderr"] = str(exc)[:200]
        return None
    if proc.returncode != 0:
        _LAST_GH_ERROR["code"] = f"gh_exit_{proc.returncode}"
        _LAST_GH_ERROR["stderr"] = (proc.stderr or "")[:200]
        return None
    try:
        return json.loads(proc.stdout)
    except ValueError:
        _LAST_GH_ERROR["code"] = "gh_bad_json"
        _LAST_GH_ERROR["stderr"] = (proc.stdout or "")[:200]
        return None


def _pending_entries():
    """List pending gated requests from the state repo (metadata only, no secrets).
    Returns (entries, diag) — diag explains an empty list (gh missing / state repo unreachable)."""
    diag = {"gh_available": shutil.which("gh") is not None, "listed": False, "error": None}
    items = _gh_api_json([f"repos/{STATE_REPO}/contents/{PENDING_DIR}", "--jq", "."])
    if items is None and not diag["gh_available"]:
        diag["error"] = _LAST_GH_ERROR["stderr"]
    out = []
    if isinstance(items, list):
        for it in items:
            if not isinstance(it, dict) or it.get("type") != "file" or not str(it.get("name", "")).endswith(".json"):
                continue
            f = _gh_api_json([f"repos/{STATE_REPO}/contents/{PENDING_DIR}/{it['name']}"])
            if not isinstance(f, dict) or not f.get("content"):
                continue
            try:
                p = json.loads(base64.b64decode(f["content"]).decode())
            except Exception:
                continue
            exp = str(p.get("exp") or "")
            try:
                exp_dt = datetime.fromisoformat(exp.replace("Z", "+00:00"))
                expired = datetime.now(timezone.utc) >= exp_dt
            except Exception:
                expired = True
            entry = {
                "action": p.get("action"), "pr": p.get("pr"), "note": p.get("note"),
                "requested_at": p.get("requested_at"), "exp": exp, "expired": expired,
                "merged": False, "approved": bool(p.get("approved")),
            }
            pr = p.get("pr")
            if isinstance(pr, int) and not expired:
                state = _gh_api_json([f"repos/dreamkinRU/drmAIcu/pulls/{pr}", "--jq", ".state"])
                if isinstance(state, str) and state.upper() != "OPEN":
                    entry["merged"] = True
            out.append(entry)
    diag["listed"] = items is not None
    if items is None and diag["error"] is None:
        diag["error"] = (_LAST_GH_ERROR["stderr"] or f"gh exit {_LAST_GH_ERROR['code']}")[:200]
    out.sort(key=lambda x: str(x.get("requested_at") or ""), reverse=True)
    return out, diag


@router.get("/pending")
async def otp_pending():
    """Read-only: pending gated requests registered by agents via request_gate (no secrets)."""
    entries, diag = _pending_entries()
    return {"success": True, "pending": entries, "diag": diag}


@router.post("/issue")
async def otp_issue(request: Request):
    """Issue a fresh OTP locally (tools/otp_display.py) for the given action and register its sha256.
    Loopback+Origin guarded. The plaintext OTP is returned ONLY to this local response — never logged."""
    from core.updater.manager import UpdateError

    try:
        _check_local_browser_request(request)
    except UpdateError as exc:
        return JSONResponse({"success": False, "error": str(exc), "code": exc.code}, status_code=exc.status)
    body = await request.json()
    action = str((body or {}).get("action") or "").strip().lower() if isinstance(body, dict) else ""
    ttl = body.get("ttl") if isinstance(body, dict) else None
    if not _ACTION_RE.fullmatch(action):
        return JSONResponse({"success": False, "error": "bad action (use e.g. merge:262)", "code": "bad_action"}, status_code=422)
    ttl = 15 if not isinstance(ttl, int) or isinstance(ttl, bool) or not (1 <= ttl <= 120) else ttl
    script = BASE / "tools" / "otp_display.py"
    proc = subprocess.run(
        [sys.executable, str(script), "issue", "--action", action, "--register", "--ttl", str(ttl)],
        cwd=str(BASE), capture_output=True, text=True, timeout=30, shell=False,
    )
    if proc.returncode != 0:
        return JSONResponse({"success": False, "error": "otp_display failed", "code": "issue_failed"}, status_code=500)
    data = _read_active()
    if not data or data.get("action") != action:
        return JSONResponse({"success": False, "error": "issued OTP not active", "code": "issue_failed"}, status_code=500)
    return {"success": True, "otp": data.get("otp"), "action": data.get("action"), "exp": data.get("exp")}


def _gh_api_raw(args, timeout=20):
    gh = shutil.which("gh")
    if not gh:
        return None, "gh_not_found", "gh not in PATH of the panel process"
    try:
        proc = subprocess.run([gh, "api"] + args, cwd=str(BASE), capture_output=True, text=True, timeout=timeout, shell=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, "gh_spawn_failed", str(exc)[:200]
    if proc.returncode != 0:
        return None, f"gh_exit_{proc.returncode}", (proc.stderr or "")[:300]
    return proc.stdout, None, None


def _pending_path(action: str) -> str:
    safe = re.sub(r"[^a-z0-9:._-]", "_", (action or "").strip().lower())[:100]
    return f"{PENDING_DIR}/{safe}.json"


@router.post("/approve")
async def otp_approve(request: Request):
    """Owner approval signal («го!») for one gated action — writes a pending record with approved=true.

    Loopback+Origin guarded. NO secret is involved: only action/pr/exp metadata go to the state repo,
    and the agent reads the approval via GET /api/otp/pending. The plaintext OTP (if the gate still
    requires one) is generated/entered locally by the owner and never passes through chat or this API."""
    from core.updater.manager import UpdateError

    try:
        _check_local_browser_request(request)
    except UpdateError as exc:
        return JSONResponse({"success": False, "error": str(exc), "code": exc.code}, status_code=exc.status)
    body = await request.json()
    action = str((body or {}).get("action") or "").strip().lower() if isinstance(body, dict) else ""
    pr = body.get("pr") if isinstance(body, dict) else None
    if not _ACTION_RE.fullmatch(action):
        return JSONResponse({"success": False, "error": "bad action (use e.g. merge:262)", "code": "bad_action"}, status_code=422)
    if pr is not None and (not isinstance(pr, int) or isinstance(pr, bool) or not (1 <= pr <= 1000000)):
        return JSONResponse({"success": False, "error": "bad pr number", "code": "bad_pr"}, status_code=422)
    now = datetime.now(timezone.utc)
    exp = now + timedelta(minutes=15)
    payload = {
        "action": action, "pr": pr or 0, "note": "approved via panel (го!)",
        "requested_at": now.isoformat(), "exp": exp.isoformat(), "approved": True,
    }
    path = _pending_path(action)
    content = base64.b64encode(json.dumps(payload).encode()).decode()
    branch = _gh_api_json([f"repos/{STATE_REPO}", "--jq", ".default_branch"])
    if not isinstance(branch, str) or not branch.strip():
        branch = "master"
    sha = _gh_api_json([f"repos/{STATE_REPO}/contents/{path}", "--jq", ".sha"])
    args = ["-X", "PUT", f"repos/{STATE_REPO}/contents/{path}",
            "-f", "message=merge_gate: panel approval (го!)", "-f", f"content={content}", "-f", f"branch={branch}"]
    if isinstance(sha, str) and sha:
        args += ["-f", f"sha={sha}"]
    _out, code, err = _gh_api_raw(args)
    if _out is None:
        return JSONResponse({"success": False, "error": f"state repo write failed ({code})", "detail": err, "code": "approve_failed"}, status_code=502)
    return {"success": True, "approved": True, "action": action, "pr": pr or 0, "exp": exp.isoformat()}
