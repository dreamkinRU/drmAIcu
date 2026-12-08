# -*- coding: utf-8 -*-
"""Wave 16 (R-194): single-use confirmation token для /api/patches/apply|delete|apply-all|rollback.

- без token → 409 confirmation_required (+confirmation_id);
- невалидный/повторный → 403 confirmation_invalid;
- валидный → операция выполняется (здесь — 400/404 по бизнес-логике, но НЕ 409/403).

Запуск: python -m pytest tests/test_wave16_patches_token.py -q
"""
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import api.routes_patches as rp  # noqa: E402
from core.plugins.confirmations import ConfirmationManager  # noqa: E402


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(rp, '_PATCH_CM', ConfirmationManager(path=str(tmp_path / 'c.json')))
    app = FastAPI()
    app.include_router(rp.router)
    return TestClient(app, base_url='http://localhost:8080')


def test_apply_requires_token_then_validates(env):
    r = env.post('/api/patches/apply', json={'patch_id': 'X1'})
    assert r.status_code == 409 and r.json()['code'] == 'confirmation_required'
    cid = r.json()['confirmation_id']
    assert cid
    r_bad = env.post('/api/patches/apply', json={'patch_id': 'X1', 'confirmation_token': 'bogus'})
    assert r_bad.status_code == 403 and r_bad.json()['code'] == 'confirmation_invalid'
    # валидный token расходуется, дальше бизнес-логика (тут patch не найден → success=false, но не 409/403)
    r_ok = env.post('/api/patches/apply', json={'patch_id': 'X1', 'confirmation_token': cid})
    assert r_ok.status_code == 200 and r_ok.json()['code'] if 'code' in r_ok.json() else True
    assert r_ok.json().get('code') not in ('confirmation_required', 'confirmation_invalid')
    r_reuse = env.post('/api/patches/apply', json={'patch_id': 'X1', 'confirmation_token': cid})
    assert r_reuse.status_code == 403


def test_delete_requires_token(env):
    r = env.post('/api/patches/delete', json={'filename': 'x.patch'})
    assert r.status_code == 409 and r.json()['operation'] == 'patches.delete'
    cid = r.json()['confirmation_id']
    r_ok = env.post('/api/patches/delete', json={'filename': 'x.patch', 'confirmation_token': cid})
    assert r_ok.status_code == 200  # not found по бизнес-логике, но token принят


def test_apply_all_and_rollback_require_token(env):
    for path in ('/api/patches/apply-all', '/api/patches/rollback'):
        r = env.post(path, json={})
        assert r.status_code == 409 and r.json()['code'] == 'confirmation_required', path
