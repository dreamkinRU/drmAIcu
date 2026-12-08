# -*- coding: utf-8 -*-
"""Wave 18 (R-197/R-198): single-use token для /api/models/registry/remove, /api/models/manager/cancel|delete, /api/mcp/servers/{sid}/restart.

Запуск: python -m pytest tests/test_wave18_models_mcp_token.py -q
"""
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import api.routes_providers as rprov  # noqa: E402
import api.routes_mcp as rmcp  # noqa: E402
from core.plugins.confirmations import ConfirmationManager  # noqa: E402

GOOD = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(rprov, '_MODELS_CM', ConfirmationManager(path=str(tmp_path / 'models.json')))
    monkeypatch.setattr(rmcp, '_MCP_CM', ConfirmationManager(path=str(tmp_path / 'mcp.json')))
    app = FastAPI()
    app.include_router(rprov.router)
    app.include_router(rmcp.router)
    return TestClient(app, base_url='http://localhost:8080')


def test_models_routes_require_token(env):
    cases = [
        ('/api/models/registry/remove', {'provider': 'ollama', 'model': 'm'}),
        ('/api/models/manager/cancel', {'job_id': 'j1'}),
        ('/api/models/manager/delete', {'repo_id': 'r', 'filename': 'f.gguf'}),
    ]
    for path, body in cases:
        r = env.post(path, json=body, headers=GOOD)
        assert r.status_code == 409 and r.json()['code'] == 'confirmation_required', path
        cid = r.json()['confirmation_id']
        r_bad = env.post(path, json={**body, 'confirmation_token': 'bogus'}, headers=GOOD)
        assert r_bad.status_code == 403 and r_bad.json()['code'] == 'confirmation_invalid', path
        # валидный token принимается (дальше бизнес-логика; главное — не 409/403)
        r_ok = env.post(path, json={**body, 'confirmation_token': cid}, headers=GOOD)
        assert r_ok.status_code != 409 and r_ok.status_code != 403, path


def test_mcp_restart_requires_token(env):
    r = env.post('/api/mcp/servers/fs1/restart', json={})
    assert r.status_code == 409 and r.json()['operation'] == 'mcp.server.restart'
    cid = r.json()['confirmation_id']
    r_reuse = env.post('/api/mcp/servers/fs1/restart', json={'confirmation_token': cid})
    assert r_reuse.status_code in (200, 4, 5) and r_reuse.status_code not in (409, 403)
