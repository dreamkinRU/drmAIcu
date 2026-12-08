# -*- coding: utf-8 -*-
"""Wave 20 (R-202): single-use token для деструктивных /api/updates/* (settings/push-main/merge-pr/resolve-pr/retest-pr/pr-update-branch/branch-delete/apply/prepare/recover/rebuild-frontend/restart).

Запуск: python -m pytest tests/test_wave20_updates_token.py -q
"""
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import api.routes_updates as rupd  # noqa: E402
from core.plugins.confirmations import ConfirmationManager  # noqa: E402

GOOD = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

DESTRUCTIVE = [
    ('/api/updates/settings', {'settings': {}}),
    ('/api/updates/push-main', {}),
    ('/api/updates/merge-pr', {'number': 1}),
    ('/api/updates/resolve-pr', {'number': 1}),
    ('/api/updates/retest-pr', {'number': 1}),
    ('/api/updates/pr-update-branch', {'number': 1}),
    ('/api/updates/branch-delete', {'branch': 'vibe/x'}),
    ('/api/updates/apply', {}),
    ('/api/updates/prepare', {}),
    ('/api/updates/recover', {'operation_id': 'op1'}),
    ('/api/updates/rebuild-frontend', {}),
    ('/api/updates/restart', {'operation_id': 'op1'}),
]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(rupd, '_UPD_CM', ConfirmationManager(path=str(tmp_path / 'upd.json')))
    monkeypatch.setattr(rupd, '_check_local_browser_request', lambda request, require_origin=True: None)  # origin-guard покрыт отдельно; здесь — token flow
    app = FastAPI()
    app.include_router(rupd.router)
    return TestClient(app, base_url='http://localhost:8080')


def test_all_destructive_require_token_409_403(env):
    for path, body in DESTRUCTIVE:
        r = env.post(path, json=body, headers=GOOD)
        assert r.status_code == 409 and r.json()['code'] == 'confirmation_required', path
        cid = r.json()['confirmation_id']
        r_bad = env.post(path, json={**body, 'confirmation_token': 'bogus'}, headers=GOOD)
        assert r_bad.status_code == 403 and r_bad.json()['code'] == 'confirmation_invalid', path
        # валидный token принимается (дальше бизнес-логика; главное — не 409/403)
        r_ok = env.post(path, json={**body, 'confirmation_token': cid}, headers=GOOD)
        assert r_ok.json().get('code') not in ('confirmation_required', 'confirmation_invalid'), (path, r_ok.text[:120])
        # повтор → 403
        r_reuse = env.post(path, json={**body, 'confirmation_token': cid}, headers=GOOD)
        assert r_reuse.status_code == 403, path


def test_check_is_non_destructive_no_token(env):
    # /api/updates/check — не деструктивно, token не требуется (только origin)
    r = env.post('/api/updates/check', json={}, headers=GOOD)
    assert r.json().get('code') != 'confirmation_required'
