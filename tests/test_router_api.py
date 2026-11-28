# -*- coding: utf-8 -*-
"""Lane4 ROUTER Phase C (issue #108): e2e REST /api/router/* через TestClient — тот же wiring, что в main.py
(local_origin_guard middleware + plugin_router + ALL_ROUTERS; main.py/nicegui НЕ импортируется — как в
tests/test_e2e_api.py). R-050 (matrix lookup/result) + R-051 (quota consume/headers), fake-server для sync.

Сценарии: read-only GET 200; mutating POST без Origin → 403 origin_required; с loopback-Origin → 200;
lookup ≤ 5 мс; record_result персистит envelope; quota hard-stop; sync через fake /api/tags.
Без реальных облачных вызовов.

Запуск: python -m pytest tests/test_router_api.py -q
"""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import core.obs as obs  # noqa: E402
import core.router as R  # noqa: E402
from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


class _LoopbackClient:
    """ASGI-shim: клиент как 127.0.0.1 (см. tests/test_e2e_api.py)."""

    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def _build_app():
    app = FastAPI(title='drmAIcu router e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


class _TagsHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({'models': [
            {'name': 'fake-coder:3b', 'size': 2 * 1073741824},
            {'name': 'fake-vl:4b', 'size': 3 * 1073741824},
        ]}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope='module')
def fake_server():
    srv = ThreadingHTTPServer(('127.0.0.1', 0), _TagsHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield 'http://127.0.0.1:%d' % srv.server_address[1]
    srv.shutdown()
    srv.server_close()


@pytest.fixture()
def client(tmp_path):
    obs.reset()
    R.configure(str(tmp_path))
    yield TestClient(_build_app(), base_url='http://localhost:8080'), tmp_path
    R.reset()
    obs.reset()


# ---------------------------------------------------------------- read-only

def test_status_read_only(client):
    c, _ = client
    r = c.get('/api/router/status')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['matrix']['models'] > 0
    assert any(p['provider'] == 'groq' for p in data['quota'])
    assert 'counters' in data['metrics'] and 'gauges' in data['metrics']


def test_matrix_read_only(client):
    c, _ = client
    r = c.get('/api/router/matrix')
    assert r.status_code == 200 and r.json()['success'] is True
    models = r.json()['models']
    assert any(m['kind'] == 'local' for m in models)
    assert any(m['kind'] == 'cloud' for m in models)
    ollama = next(m for m in models if m['provider'] == 'ollama' and 'coder' in m['model'])
    assert 'code' in ollama['capabilities']


def test_quota_read_only(client):
    c, _ = client
    r = c.get('/api/router/quota')
    assert r.status_code == 200
    groq = next(p for p in r.json()['providers'] if p['provider'] == 'groq')
    assert groq['tokens_hour'] == 30000 and groq['req_day'] == 14400
    r = c.get('/api/router/quota/groq')
    assert r.status_code == 200 and r.json()['remaining']['tokens_hour'] == 30000


# ---------------------------------------------------------------- mutating guard

def test_lookup_rejected_without_origin(client):
    c, _ = client
    r = c.post('/api/router/lookup', json={'task': {'kind': 'code'}})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'


def test_quota_reset_rejected_without_origin(client):
    c, _ = client
    r = c.post('/api/router/quota/reset', json={})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'


# ---------------------------------------------------------------- lookup / result

def test_lookup_ok_local_first(client):
    c, _ = client
    r = c.post('/api/router/lookup', json={'task': {'kind': 'code', 'context_tokens': 4096}}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    d = r.json()['decision']
    assert {'model', 'provider', 'reason', 'latency_ms'} <= set(d)
    assert d['provider'] == 'ollama' and d['model']
    assert d['latency_ms'] <= 5


def test_lookup_empty_candidates_when_cloud_hard_stopped(client):
    c, _ = client
    r = c.post('/api/router/quota/headers', json={
        'provider': 'gemini',
        'headers': {'x-ratelimit-remaining-requests': '0', 'x-ratelimit-remaining-tokens': '0'},
    }, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    r = c.post('/api/router/lookup', json={'task': {'kind': 'chat', 'requires_vision': True}}, headers=GOOD_ORIGIN)
    d = r.json()['decision']
    assert d['candidates'] == 0 and d['model'] == '' and 'no candidate' in d['reason']


def test_result_persists_envelope(client):
    c, tmp = client
    r = c.post('/api/router/result', json={
        'task': {'kind': 'code'}, 'provider': 'ollama', 'model': 'qwen2.5-coder:1.5b',
        'ok': True, 'latency_ms': 80, 'tokens': 640,
    }, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['result']['success_rate'] == 1.0
    path = os.path.join(str(tmp), 'data', 'router', 'matrix.json')
    assert os.path.isfile(path)
    raw = json.loads(open(path, encoding='utf-8').read())
    assert raw['owner'] == 'core/router' and raw['schema_version'] == 1
    r = c.get('/api/router/matrix')
    entry = next(m for m in r.json()['models'] if m['provider'] == 'ollama' and m['model'] == 'qwen2.5-coder:1.5b')
    assert entry['attempts'] == 1 and entry['successes'] == 1


# ---------------------------------------------------------------- quota API

def test_quota_consume_hard_stop_via_api(client):
    c, _ = client
    r = c.post('/api/router/quota/consume', json={'provider': 'groq', 'tokens': 31000}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    body = r.json()
    assert body['consume']['ok'] is False and body['consume']['code'] == 'tokens_hour_exhausted'
    assert body['remaining']['hard_stopped'] is True
    r = c.post('/api/router/quota/consume', json={'provider': 'groq', 'tokens': 100}, headers=GOOD_ORIGIN)
    assert r.json()['consume']['ok'] is True
    assert r.json()['remaining']['tokens_hour'] == 29900
    r = c.get('/api/router/quota/groq')
    assert r.json()['remaining']['used_tokens_hour'] == 100


def test_quota_headers_via_api(client):
    c, _ = client
    r = c.post('/api/router/quota/headers', json={
        'provider': 'groq', 'headers': {'x-ratelimit-remaining-tokens': '42', 'x-ratelimit-remaining-requests': '7'},
    }, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    assert r.json()['applied']['remaining']['tokens_hour'] == 42
    assert r.json()['applied']['remaining']['req_day'] == 7


def test_quota_consume_requires_provider(client):
    c, _ = client
    r = c.post('/api/router/quota/consume', json={'tokens': 5}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'provider_required'


# ---------------------------------------------------------------- sync (fake-server)

def test_sync_with_fake_server(client, fake_server):
    c, _ = client
    r = c.post('/api/router/sync', json={'url': fake_server, 'timeout': 2.0}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    added = {a['model'] for a in r.json()['added']}
    assert 'fake-coder:3b' in added and 'fake-vl:4b' in added
    r = c.get('/api/router/matrix')
    models = {m['model'] for m in r.json()['models']}
    assert 'fake-coder:3b' in models


def test_sync_ssrf_url_rejected(client):
    c, _ = client
    r = c.post('/api/router/sync', json={'url': 'http://169.254.169.254/latest'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    assert r.json()['probe']['ok'] is False and r.json()['added'] == []
