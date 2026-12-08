# -*- coding: utf-8 -*-
"""5.1 Stage 6: /api/system/waves — единый источник плана волн (core/waves.py).

Запуск: python -m pytest tests/test_5_1_stage6_waves.py -q
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from api.routes_system import router as system_router  # noqa: E402


def _client():
    app = FastAPI()
    app.include_router(system_router)
    return TestClient(app)


def test_waves_endpoint_shape():
    r = _client().get('/api/system/waves')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['waves'] and data['waves'][0]['wave'] == '5.0.0'
    stages = data['waves'][0]['stages']
    assert stages and all(s['status'] in ('done', 'doing', 'pending') for s in stages)
    prog = data['waves'][0]['progress']
    assert prog['done'] == sum(1 for s in stages if s['status'] == 'done')
    assert prog['total'] == len(stages)
