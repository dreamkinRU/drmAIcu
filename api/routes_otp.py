# -*- coding: utf-8 -*-
"""OTP badge (issue #241 follow-up, PR #246 action gate): read-only endpoint для шапки UI.

GET /api/otp/current читает локальный кэш владельца (~/.drmaicu-otp.json, тот же файл,
что пишет tools/otp_display.py) и отдаёт активный одноразовый код для показа в шапке.
Секрет виден только на локальной машине владельца; в state-репо/Studio — только sha256.
"""
import json
import os
from datetime import datetime, timezone

from fastapi import APIRouter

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
    data = _read_active()
    if not data:
        return {"success": True, "active": False, "otp": None, "action": None, "exp": None}
    return {
        "success": True,
        "active": True,
        "otp": data.get("otp"),
        "action": data.get("action"),
        "exp": data.get("exp"),
    }
