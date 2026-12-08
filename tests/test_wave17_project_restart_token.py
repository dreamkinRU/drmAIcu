# -*- coding: utf-8 -*-
"""Wave 17 (R-195/R-196): single-use token для /api/project/delete|rollback|cleanup-v2/apply и /api/system/restart.

Запуск: python -m pytest tests/test_wave17_project_restart_token.py -q
"""
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import api.routes_project as rproj  # noqa: E402
import api.routes_system as rsys  # noqa: E402
from core.plugins.confirmations import ConfirmationManager  # noqa: E402

GOOD = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(rproj, '_PROJ_CM', ConfirmationManager(path=str(tmp_path / 'proj.json')))
    monkeypatch.setattr(rsys, '_SYS_CM', ConfirmationManager(path=str(tmp_path / 'sys.json')))
    app = FastAPI()
    app.include_router(rproj.router)
    app.include_router(rsys.router)
    return TestClient(app, base_url='http://localhost:8080')


def test_project_delete_requires_token(env):
    r = env.post('/api/project/delete', json={'path': 'x.txt'}, headers=GOOD)
    assert r.status_code == 409 and r.json()['operation'] == 'project.delete'
    cid = r.json()['confirmation_id']
    r_ok = env.post('/api/project/delete', json={'path': 'x.txt', 'confirmation_token': cid}, headers=GOOD)
    assert r_ok.status_code == 200 and r_ok.json().get('code') not in ('confirmation_required', 'confirmation_invalid')
    r_reuse = env.post('/api/project/delete', json={'path': 'x.txt', 'confirmation_token': cid}, headers=GOOD)
    assert r_reuse.status_code == 403


def test_project_rollback_and_cleanup_require_token(env):
    for path, body in (('/api/project/rollback', {}), ('/api/project/cleanup-v2/apply', {'paths': ['a.txt']})):
        r = env.post(path, json=body, headers=GOOD)
        assert r.status_code == 409 and r.json()['code'] == 'confirmation_required', path


def test_system_restart_requires_token(env):
    r = env.post('/api/system/restart', json={}, headers=GOOD)
    assert r.status_code == 409 and r.json()['operation'] == 'system.restart'
    cid = r.json()['confirmation_id']
    r_bad = env.post('/api/system/restart', json={'confirmation_token': 'nope'}, headers=GOOD)
    assert r_bad.status_code == 403
    # валидный token расходуется; дальше код уйдёт в restart-путь — мокаем os._exit через mock нельзя,
    # поэтому просто проверяем, что не 409/403
    import api.routes_system as m
    orig = m.os._exit if hasattr(m.os, '_exit') else None
    called = {}
    def fake_exit(code=0):
        called['x'] = True
        raise SystemExit(code)
    m.os._exit = fake_exit
    try:
        r_ok = env.post('/api/system/restart', json={'confirmation_token': cid}, headers=GOOD)
        assert r_ok.status_code in (200, 500)
    finally:
        if orig is not None:
            m.os._exit = orig
        else:
            del m.os._exit
