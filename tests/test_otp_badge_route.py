# -*- coding: utf-8 -*-
"""OTP-бейдж в шапке: GET /api/otp/current отдаёт только статус (active/action/exp) — НИКОГДА plaintext OTP."""
import json
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.routes_otp as routes_otp
from api.routes_otp import router as otp_router


def _client():
    app = FastAPI()
    app.include_router(otp_router)
    return TestClient(app)


def test_otp_current_absent(tmp_path, monkeypatch):
    monkeypatch.setattr(routes_otp, "CACHE", str(tmp_path / "none.json"))
    d = _client().get("/api/otp/current").json()
    assert d["success"] is True and d["active"] is False and "otp" not in d


def test_otp_current_active(tmp_path, monkeypatch):
    exp = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    p = tmp_path / "otp.json"
    p.write_text(json.dumps({"otp": "a" * 64, "action": "merge:234", "exp": exp}), encoding="utf-8")
    monkeypatch.setattr(routes_otp, "CACHE", str(p))
    d = _client().get("/api/otp/current").json()
    assert d["active"] is True and d["action"] == "merge:234" and "otp" not in d


def test_otp_current_expired(tmp_path, monkeypatch):
    exp = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    p = tmp_path / "otp.json"
    p.write_text(json.dumps({"otp": "b" * 64, "action": "push", "exp": exp}), encoding="utf-8")
    monkeypatch.setattr(routes_otp, "CACHE", str(p))
    d = _client().get("/api/otp/current").json()
    assert d["active"] is False and "otp" not in d
