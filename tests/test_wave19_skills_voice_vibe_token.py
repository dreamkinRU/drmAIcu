# -*- coding: utf-8 -*-
"""Wave 19 (R-199/R-200/R-201): single-use token для skills rollback, voice channel/reset + cloud-consent, vibe runs/cancel + auto/kill.

Запуск: python -m pytest tests/test_wave19_skills_voice_vibe_token.py -q
"""
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import api.routes_skills as rsk  # noqa: E402
import api.routes_voice as rvo  # noqa: E402
import api.routes_vibe as rvib  # noqa: E402
from core.plugins.confirmations import ConfirmationManager  # noqa: E402

GOOD = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    for mod, attr in ((rsk, '_SKILLS_CM'), (rvo, '_VOICE_CM'), (rvib, '_VIBE_CM')):
        monkeypatch.setattr(mod, attr, ConfirmationManager(path=str(tmp_path / (attr + '.json'))))
    app = FastAPI()
    app.include_router(rsk.router)
    app.include_router(rvo.router)
    app.include_router(rvib.router)
    return TestClient(app, base_url='http://localhost:8080')


def _check_409_403(env, method, path, body, headers=GOOD):
    r = env.post(path, json=body, headers=headers)
    assert r.status_code == 409 and r.json()['code'] == 'confirmation_required', path
    cid = r.json()['confirmation_id']
    r_bad = env.post(path, json={**body, 'confirmation_token': 'bogus'}, headers=headers)
    assert r_bad.status_code == 403 and r_bad.json()['code'] == 'confirmation_invalid', path
    return cid


def test_skills_rollback_requires_token(env):
    cid = _check_409_403(env, 'post', '/api/skills/my-skill/rollback', {})
    r = env.post('/api/skills/my-skill/rollback', json={'confirmation_token': cid})
    assert r.status_code not in (409, 403)


def test_voice_routes_require_token(env):
    _check_409_403(env, 'post', '/api/voice/channel/reset', {}, GOOD)
    _check_409_403(env, 'post', '/api/voice/cloud-consent', {'enabled': True, 'note': 'x'}, GOOD)


def test_vibe_routes_require_token(env):
    _check_409_403(env, 'post', '/api/vibe/runs/abc/cancel', {}, GOOD)
    _check_409_403(env, 'post', '/api/vibe/auto/kill', {}, GOOD)
