#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Owner-side one-time code for gated actions (push / commit / merge / delete).

The secret is generated and shown ONLY on the owner's screen (this terminal).
Only its sha256 hash is registered in the private state repo, so no one in the
Mistral Studio workspace (and no admin) can ever see the code itself.

Usage:
  python tools/otp_display.py issue --action merge:236 [--ttl 15] [--register]
  python tools/otp_display.py show      # re-print the current unexpired code
  python tools/otp_display.py clear     # wipe local cache

Local cache: ~/.drmaicu-otp.json (owner machine only). State repo: dreamkinRU/drmaicu-gate-state
(--register uses `gh api`, needs write access to that repo).
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

CACHE = os.path.expanduser("~/.drmaicu-otp.json")
STATE_REPO = "dreamkinRU/drmaicu-gate-state"
STATE_PATH = ".merge-gate/otp.json"


def _now():
    return datetime.now(timezone.utc)


def _box(code):
    line = "#" * (len(code) + 8)
    print()
    print(line)
    print("#   OTP: " + code + "   #")
    print(line)
    print("#  valid until " + _exp_str() + " (single-use)  #")
    print(line)
    print()


def _exp_str():
    try:
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f).get("exp", "?")
    except Exception:
        return "?"


def _save(action, code, ttl):
    exp = (_now() + timedelta(minutes=ttl)).isoformat()
    data = {
        "action": action,
        "otp": code,
        "hash": hashlib.sha256(code.encode()).hexdigest(),
        "exp": exp,
    }
    tmp = CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, CACHE)
    try:
        os.chmod(CACHE, 0o600)
    except OSError:
        pass
    return data


def _register(data):
    """Write ONLY the hash (+action+pr+exp) into the private state repo via gh api."""
    payload = {
        "hash": data["hash"],
        "action": data["action"],
        "exp": data["exp"],
    }
    action = data.get("action") or ""
    if action.startswith("merge:") and action.split(":", 1)[1].isdigit():
        payload["pr"] = int(action.split(":", 1)[1])
    import base64

    body = {
        "message": "otp_display: register hash for gated action",
        "content": base64.b64encode(json.dumps(payload).encode()).decode(),
    }
    get = subprocess.run(
        ["gh", "api", f"repos/{STATE_REPO}/contents/{STATE_PATH}", "--jq", ".sha"],
        capture_output=True, text=True,
    )
    if get.returncode == 0 and get.stdout.strip() and get.stdout.strip() != "null":
        body["sha"] = get.stdout.strip()
    put = subprocess.run(
        ["gh", "api", "-X", "PUT", f"repos/{STATE_REPO}/contents/{STATE_PATH}",
         "-f", f"message={body['message']}", "-f", f"content={body['content']}",
         *(["-f", f"sha={body['sha']}"] if "sha" in body else [])],
        capture_output=True, text=True,
    )
    if put.returncode != 0:
        print("register failed (run without --register and use register_otp workflow instead):")
        print(put.stderr.strip()[:300], file=sys.stderr)
        return False
    print("hash registered in " + STATE_REPO + " (secret stays on this screen only)")
    return True


def cmd_issue(args):
    import secrets

    code = secrets.token_hex(32)
    data = _save(args.action, code, args.ttl)
    _box(code)
    print("action : " + args.action)
    print("sha256 : " + data["hash"])
    print("exp    : " + data["exp"])
    if args.register:
        _register(data)
    else:
        print("\n(not registered — pass --register to write the hash into the state repo)")


def cmd_show(args):
    try:
        with open(CACHE, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        print("no active OTP (cache missing)", file=sys.stderr)
        return 1
    exp = datetime.fromisoformat(data["exp"].replace("Z", "+00:00"))
    if _now() >= exp:
        print("OTP expired at " + data["exp"], file=sys.stderr)
        return 1
    _box(data["otp"])
    print("action : " + data.get("action", "?"))
    return 0


def cmd_clear(args):
    try:
        os.remove(CACHE)
        print("local OTP cache wiped")
    except FileNotFoundError:
        print("nothing to clear")
    return 0


def _pending_list():
    """All pending gated requests (per-action files .merge-gate/pending/*.json; fallback: pending.json)."""
    import base64
    get = subprocess.run(
        ["gh", "api", f"repos/{STATE_REPO}/contents/.merge-gate/pending", "--jq", "."],
        capture_output=True, text=True,
    )
    out = []
    if get.returncode == 0 and get.stdout.strip() and get.stdout.strip() != "null":
        try:
            items = json.loads(get.stdout)
        except ValueError:
            items = []
        if isinstance(items, list):
            for it in items:
                if not isinstance(it, dict) or it.get("type") != "file" or not str(it.get("name", "")).endswith(".json"):
                    continue
                f = subprocess.run(
                    ["gh", "api", f"repos/{STATE_REPO}/contents/.merge-gate/pending/{it['name']}", "--jq", ".content"],
                    capture_output=True, text=True,
                )
                if f.returncode != 0 or not f.stdout.strip() or f.stdout.strip() == "null":
                    continue
                try:
                    out.append(json.loads(base64.b64decode(f.stdout.strip()).decode()))
                except Exception:
                    continue
    if not out:
        get = subprocess.run(
            ["gh", "api", f"repos/{STATE_REPO}/contents/.merge-gate/pending.json", "--jq", ".content"],
            capture_output=True, text=True,
        )
        if get.returncode == 0 and get.stdout.strip() and get.stdout.strip() != "null":
            try:
                out.append(json.loads(base64.b64decode(get.stdout.strip()).decode()))
            except Exception:
                pass
    out.sort(key=lambda p: str(p.get("requested_at") or ""), reverse=True)
    return out


def cmd_pending(args):
    """Show all pending gated requests registered by agents (request_gate) — metadata only, never a secret."""
    pendings = _pending_list()
    if not pendings:
        print("no pending gated requests")
        return 1
    for i, pending in enumerate(pendings):
        if i:
            print()
        print("pending action : " + str(pending.get("action")))
        if pending.get("pr"):
            print("pr             : " + str(pending.get("pr")))
        if pending.get("note"):
            print("note           : " + str(pending.get("note")))
        print("requested_at   : " + str(pending.get("requested_at")))
        print("expires        : " + str(pending.get("exp")))
        print("approve        : python tools/otp_display.py issue --action \"%s\" --register" % pending.get("action"))
    return 0


def main():
    ap = argparse.ArgumentParser(description="Owner one-time code display (gated actions)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_pending = sub.add_parser("pending", help="show pending gated request from the agent (request_gate)")
    p_pending.set_defaults(fn=cmd_pending)
    p_issue = sub.add_parser("issue", help="generate + show a new OTP")
    p_issue.add_argument("--action", required=True, help="e.g. merge:236 or push:vibe/foo")
    p_issue.add_argument("--ttl", type=int, default=15, help="minutes (default 15)")
    p_issue.add_argument("--register", action="store_true", help="write sha256 hash into state repo via gh api")
    p_issue.set_defaults(fn=cmd_issue)
    p_show = sub.add_parser("show", help="re-print current unexpired OTP")
    p_show.set_defaults(fn=cmd_show)
    p_clear = sub.add_parser("clear", help="wipe local cache")
    p_clear.set_defaults(fn=cmd_clear)
    args = ap.parse_args()
    return args.fn(args) or 0


if __name__ == "__main__":
    sys.exit(main())
