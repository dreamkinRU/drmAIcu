# -*- coding: utf-8 -*-
"""Wave 11 (R-185): POST /api/agents/cancel — внешняя отмена активного run (last_run_context).

- без Origin → 403 origin_required;
- с Origin без token → 409 confirmation_required (+confirmation_id, ttl 900);
- невалидный/повторный token → 403 confirmation_invalid (single-use);
- валидный token + активный run → 200 cancelled=true, ctx.cancelled=True;
- валидный token без активного run → 200 cancelled=false.

Запуск: python -m pytest tests/test_wave11_cancel_api.py -q
"""
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core.kernel import RunContext  # noqa: E402
from core.plugins.confirmations import ConfirmationManager  # noqa: E402
import api.routes_agents as ra  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


class _FakeEngine:
    def __init__(self):
        self.last_run_context = None


@pytest.fixture()
def env(tmp_path, monkeypatch):
    engine = _FakeEngine()
    monkeypatch.setattr(ra, 'get_engine', lambda: engine)
    monkeypatch.setattr(ra, '_CANCEL_CM', ConfirmationManager(path=str(tmp_path / 'cancel.json')))
    app = FastAPI()
    app.include_router(ra.router)
    return engine, TestClient(app, base_url='http://localhost:8080')


def test_cancel_router_registered():
    paths = {r.path for r in ra.router.routes}
    assert '/api/agents/cancel' in paths


def test_cancel_origin_guard_403_without_origin(env):
    _, client = env
    r = client.post('/api/agents/cancel', json={})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'


def test_cancel_confirmation_flow_and_run_cancel(env):
    engine, client = env
    engine.last_run_context = RunContext()
    r = client.post('/api/agents/cancel', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 409 and r.json()['code'] == 'confirmation_required'
    cid = r.json()['confirmation_id']
    assert cid and r.json()['ttl_sec'] == 900
    assert engine.last_run_context.cancelled is False

    r_bad = client.post('/api/agents/cancel', json={'confirmation_token': 'bogus'}, headers=GOOD_ORIGIN)
    assert r_bad.status_code == 403 and r_bad.json()['code'] == 'confirmation_invalid'

    r_ok = client.post('/api/agents/cancel', json={'confirmation_token': cid}, headers=GOOD_ORIGIN)
    assert r_ok.status_code == 200 and r_ok.json()['success'] is True and r_ok.json()['cancelled'] is True
    assert engine.last_run_context.cancelled is True

    r_reuse = client.post('/api/agents/cancel', json={'confirmation_token': cid}, headers=GOOD_ORIGIN)
    assert r_reuse.status_code == 403 and r_reuse.json()['code'] == 'confirmation_invalid'


def test_cancel_no_active_run(env):
    engine, client = env
    engine.last_run_context = None
    r = client.post('/api/agents/cancel', json={}, headers=GOOD_ORIGIN)
    cid = r.json()['confirmation_id']
    r_ok = client.post('/api/agents/cancel', json={'confirmation_token': cid}, headers=GOOD_ORIGIN)
    assert r_ok.status_code == 200 and r_ok.json()['cancelled'] is False


def test_run_active_read_only(env):
    engine, client = env
    engine.last_run_context = None
    r = client.get('/api/agents/run/active')
    assert r.status_code == 200 and r.json() == {'success': True, 'active': False}
    engine.last_run_context = RunContext()
    r = client.get('/api/agents/run/active')
    assert r.json()['active'] is True
    engine.last_run_context.cancellation.cancel()
    r = client.get('/api/agents/run/active')
    assert r.json()['active'] is False
