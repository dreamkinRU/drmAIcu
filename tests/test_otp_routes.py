# -*- coding: utf-8 -*-
"""Bell-OTP modal backend: GET /api/otp/pending (read-only metadata) + POST /api/otp/issue (loopback-guarded).

Pending list comes from the state repo via gh api and NEVER contains the OTP itself.
POST /api/otp/issue runs tools/otp_display.py locally and returns the plaintext OTP only
to the local browser response (never logged)."""
import base64
import json
import os
import sys
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import api.routes_otp as routes_otp  # noqa: E402
from api.routes_otp import router as otp_router  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


class _LoopbackClient:
    """ASGI-shim: TestClient sets scope['client']=('testclient', ...) — force 127.0.0.1 like a real local run."""

    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def _client():
    app = FastAPI()
    app.include_router(otp_router)
    return TestClient(_LoopbackClient(app), base_url='http://localhost:8080')


def _b64(payload):
    return base64.b64encode(json.dumps(payload).encode()).decode()


def _exp(minutes):
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def test_pending_empty_when_gh_unavailable(monkeypatch):
    monkeypatch.setattr(routes_otp, "_gh_api_json", lambda args, timeout=15: None)
    d = _client().get("/api/otp/pending").json()
    assert d["success"] is True and d["pending"] == []
    assert "diag" in d and "gh_available" in d["diag"]


def test_pending_lists_metadata_only_and_marks_expired(monkeypatch):
    future = _exp(10)
    past = _exp(-5)
    files = {
        f"repos/{routes_otp.STATE_REPO}/contents/{routes_otp.PENDING_DIR}": [
            {"type": "file", "name": "merge_262.json"},
            {"type": "file", "name": "push_vibe_x.json"},
            {"type": "file", "name": "not-json.txt"},
            {"type": "dir", "name": "sub"},
        ],
        f"repos/{routes_otp.STATE_REPO}/contents/{routes_otp.PENDING_DIR}/merge_262.json": {
            "content": _b64({"action": "merge:262", "pr": 262, "note": "docs", "requested_at": "2026-12-02T10:00:00+00:00", "exp": future}),
        },
        f"repos/{routes_otp.STATE_REPO}/contents/{routes_otp.PENDING_DIR}/push_vibe_x.json": {
            "content": _b64({"action": "push:vibe/x", "requested_at": "2026-12-02T11:00:00+00:00", "exp": past}),
        },
    }
    monkeypatch.setattr(routes_otp, "_gh_api_json", lambda args, timeout=15: files.get(args[0]))
    d = _client().get("/api/otp/pending").json()
    assert d["success"] is True
    pending = d["pending"]
    assert len(pending) == 2
    by_action = {p["action"]: p for p in pending}
    assert by_action["merge:262"]["pr"] == 262 and by_action["merge:262"]["expired"] is False
    assert by_action["push:vibe/x"]["expired"] is True
    for p in pending:
        assert "otp" not in p and "hash" not in p
    assert pending[0]["action"] == "push:vibe/x"  # sorted by requested_at desc


def test_issue_rejected_without_origin():
    r = _client().post("/api/otp/issue", json={"action": "merge:262"})
    assert r.status_code == 403


def test_issue_rejected_cross_site():
    r = _client().post(
        "/api/otp/issue", json={"action": "merge:262"},
        headers={'Origin': 'https://attacker.example', 'Sec-Fetch-Site': 'cross-site'},
    )
    assert r.status_code == 403


def test_issue_bad_action_422(monkeypatch):
    monkeypatch.setattr(routes_otp, "_gh_api_json", lambda args, timeout=15: None)
    r = _client().post("/api/otp/issue", json={"action": "merge:262; rm -rf /"}, headers=GOOD_ORIGIN)
    assert r.status_code == 422
    assert r.json()["code"] == "bad_action"


def test_issue_success_returns_otp_once_locally(tmp_path, monkeypatch):
    calls = {}

    def fake_run(cmd, **kwargs):
        calls["cmd"] = cmd
        class P:
            returncode = 0
            stdout = ""
            stderr = ""
        return P()

    monkeypatch.setattr(routes_otp.subprocess, "run", fake_run)
    cache = tmp_path / "otp.json"
    cache.write_text(json.dumps({"otp": "c" * 64, "action": "merge:262", "exp": _exp(15)}), encoding="utf-8")
    monkeypatch.setattr(routes_otp, "CACHE", str(cache))
    r = _client().post("/api/otp/issue", json={"action": "Merge:262", "ttl": 15}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    d = r.json()
    assert d["success"] is True and d["otp"] == "c" * 64 and d["action"] == "merge:262"
    assert "issue" in calls["cmd"] and "--action" in calls["cmd"] and "merge:262" in calls["cmd"]
    assert "--register" in calls["cmd"]


def test_issue_subprocess_failure_500(tmp_path, monkeypatch):
    def fake_run(cmd, **kwargs):
        class P:
            returncode = 1
            stdout = ""
            stderr = "boom"
        return P()

    monkeypatch.setattr(routes_otp.subprocess, "run", fake_run)
    monkeypatch.setattr(routes_otp, "CACHE", str(tmp_path / "none.json"))
    r = _client().post("/api/otp/issue", json={"action": "merge:262"}, headers=GOOD_ORIGIN)
    assert r.status_code == 500
    assert r.json()["code"] == "issue_failed"


def test_issue_ttl_clamped(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["ttl"] = cmd[cmd.index("--ttl") + 1]
        class P:
            returncode = 0
            stdout = ""
            stderr = ""
        return P()

    monkeypatch.setattr(routes_otp.subprocess, "run", fake_run)
    cache = tmp_path / "otp.json"
    cache.write_text(json.dumps({"otp": "d" * 64, "action": "push:x", "exp": _exp(15)}), encoding="utf-8")
    monkeypatch.setattr(routes_otp, "CACHE", str(cache))
    r = _client().post("/api/otp/issue", json={"action": "push:x", "ttl": 9999}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and seen["ttl"] == "15"


def test_pending_marks_merged_pr(monkeypatch):
    future = _exp(10)
    files = {
        f"repos/{routes_otp.STATE_REPO}/contents/{routes_otp.PENDING_DIR}": [
            {"type": "file", "name": "merge_272.json"},
            {"type": "file", "name": "merge_271.json"},
        ],
        f"repos/{routes_otp.STATE_REPO}/contents/{routes_otp.PENDING_DIR}/merge_272.json": {
            "content": _b64({"action": "merge:272", "pr": 272, "requested_at": "2026-12-03T11:00:00+00:00", "exp": future}),
        },
        f"repos/{routes_otp.STATE_REPO}/contents/{routes_otp.PENDING_DIR}/merge_271.json": {
            "content": _b64({"action": "merge:271", "pr": 271, "requested_at": "2026-12-03T10:00:00+00:00", "exp": future}),
        },
        "repos/dreamkinRU/drmAIcu/pulls/272": "MERGED",
        "repos/dreamkinRU/drmAIcu/pulls/271": "OPEN",
    }
    monkeypatch.setattr(routes_otp, "_gh_api_json", lambda args, timeout=15: files.get(args[0]))
    d = _client().get("/api/otp/pending").json()
    by_action = {p["action"]: p for p in d["pending"]}
    assert by_action["merge:272"]["merged"] is True
    assert by_action["merge:271"]["merged"] is False
