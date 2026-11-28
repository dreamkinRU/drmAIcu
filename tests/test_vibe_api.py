# -*- coding: utf-8 -*-
"""Lane4 VIBE (issue #110): e2e REST /api/vibe/* (api/routes_vibe.py в ALL_ROUTERS) — TestClient, без nicegui.

Read-only GET; mutating POST под origin-guard (403 без Origin, 200 с loopback Origin); loop — инъекция моков
(set_vibe_loop), state в tmp_path.
"""
import json
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core import vibe as _vibe  # noqa: E402
from core.vibe import loop as _loop  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

PATCH_OK = {'patch_id': 'vibe-api', 'operations': [
    {'target_file': 'tools/notes.txt', 'type': 'full_replace', 'full_file_content': 'hi'}]}


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu vibe e2e')
    app.middleware('http')(local_origin_guard)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture()
def client(tmp_path):
    _vibe.reset_cache()
    lp = _loop.VibeLoop(
        llm=lambda prompt, model=None, provider=None: json.dumps(PATCH_OK),
        router=lambda t: {'model': 'm', 'provider': 'ollama', 'reason': 'test'},
        skills=None,
        preview=lambda p: {'success': True, 'operations': p.get('operations', [])},
        test_apply=lambda p: {'success': True},
        apply=lambda p: {'success': True, 'report': {'files': ['tools/notes.txt']}},
        base_dir=str(tmp_path),
    )
    _loop.set_vibe_loop(lp)
    yield TestClient(build_app(), base_url='http://localhost:8080')
    _loop.set_vibe_loop(None)
    _vibe.reset_cache()


def test_read_only_endpoints(client):
    for path in ('/api/vibe/status', '/api/vibe/runs', '/api/vibe/journal', '/api/vibe/metrics'):
        r = client.get(path)
        assert r.status_code == 200, path
        assert r.json()['success'] is True, path
    st = client.get('/api/vibe/status').json()['status']
    assert st['runs_total'] == 0 and st['modes'] == ['single', 'orchestrated']


def test_run_rejected_without_origin(client):
    r = client.post('/api/vibe/run', json={'request': 'сделай заметку'})
    assert r.status_code == 403
    assert r.json()['code'] == 'origin_required'


def test_run_apply_flow_with_origin(client):
    r = client.post('/api/vibe/run', json={'request': 'обнови tools/notes.txt', 'apply': True}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    body = r.json()
    assert body['success'] is True
    run = body['run']
    assert run['status'] == 'applied'
    rid = run['run_id']
    d = client.get('/api/vibe/runs/' + rid)
    assert d.status_code == 200 and d.json()['run']['run_id'] == rid
    assert isinstance(d.json()['journal'], list)
    runs = client.get('/api/vibe/runs').json()['runs']
    assert len(runs) == 1 and runs[0]['status'] == 'applied'
    m = client.get('/api/vibe/metrics').json()['metrics']
    assert m['counters']['applied'] == 1
    assert m['vibe_first_iteration_success_rate'] == 1.0


def test_run_preview_then_apply_endpoint(client):
    r = client.post('/api/vibe/run', json={'request': 'заметка'}, headers=GOOD_ORIGIN)
    rid = r.json()['run']['run_id']
    assert r.json()['run']['status'] == 'preview_ready'
    a = client.post('/api/vibe/runs/%s/apply' % rid, json={}, headers=GOOD_ORIGIN)
    assert a.status_code == 200 and a.json()['run']['status'] == 'applied'


def test_unknown_run_404(client):
    assert client.get('/api/vibe/runs/nope').status_code == 404
    r = client.post('/api/vibe/runs/nope/cancel', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 404
    r = client.post('/api/vibe/runs/nope/resume', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 404


def test_feedback_bad_verdict_422(client):
    r = client.post('/api/vibe/run', json={'request': 'x'}, headers=GOOD_ORIGIN)
    rid = r.json()['run']['run_id']
    f = client.post('/api/vibe/runs/%s/feedback' % rid, json={'verdict': 'meh'}, headers=GOOD_ORIGIN)
    assert f.status_code == 422
    f2 = client.post('/api/vibe/runs/%s/feedback' % rid, json={'verdict': 'ok'}, headers=GOOD_ORIGIN)
    assert f2.status_code == 200 and f2.json()['success'] is True


def test_run_empty_request_422(client):
    r = client.post('/api/vibe/run', json={'request': '  '}, headers=GOOD_ORIGIN)
    assert r.status_code == 422
    assert r.json()['code'] == 'empty_request'


def test_confirm_endpoint_requires_patch(client):
    r = client.post('/api/vibe/run', json={'request': 'x'}, headers=GOOD_ORIGIN)
    rid = r.json()['run']['run_id']
    c = client.post('/api/vibe/runs/%s/confirm' % rid, json={}, headers=GOOD_ORIGIN)
    # patch есть (non-critical) — token выдаётся, но apply без token для non-critical проходит и без него
    assert c.status_code == 200 and c.json()['success'] is True
    c2 = client.post('/api/vibe/runs/nope/confirm', json={}, headers=GOOD_ORIGIN)
    assert c2.status_code == 404
