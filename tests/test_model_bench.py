# -*- coding: utf-8 -*-
"""lane28 MODEL-MGMT (issue #158): R-097 бенчмарки — unit-тесты core/models/bench.py + e2e REST /api/models/bench/*.

- fixtures: детерминированные, из data/models/bench/fixtures.json (в git) + fallback DEFAULT_FIXTURES;
- run_bench: ollama NDJSON stream и openai SSE stream (инъектируемый transport) → tok/s, TTFT, tokens;
- история data/models/bench/history.json — envelope (owner 'core/models/bench', schema_version=1), fail closed на unknown schema, cap;
- ошибка транспорта → ok=False, запись в историю, но без падения;
- OBS-01: counter models.bench.runs, gauges models.bench.ttft_sec.last / tps.last, событие models.bench.run;
- e2e: GET /api/models/bench 200 (read-only, без Origin); POST /api/models/bench/run без Origin → 403 origin_required,
  с loopback-Origin → 200 против fake ollama-сервера; без model → 400.

Запуск: python -m pytest tests/test_model_bench.py -q
"""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import core.obs as obs  # noqa: E402
import core.router as R  # noqa: E402
from core import model_registry as mr  # noqa: E402
from core.models import manager as mm  # noqa: E402
from core.models import bench as mb  # noqa: E402
from guards import storage_envelope  # noqa: E402


@pytest.fixture()
def env(tmp_path):
    obs.reset()
    R.configure(str(tmp_path))
    mr.configure(str(tmp_path))
    mm.configure(str(tmp_path))
    yield tmp_path
    mm.reset()
    mr.reset()
    R.reset()
    obs.reset()


def _data_models(tmp_path):
    return os.path.join(str(tmp_path), 'data', 'models')


# ---------------------------------------------------------------- fixtures / parse

def test_fixtures_deterministic_from_data():
    fx = mb.load_fixtures(BASE)  # реальный каталог репо: data/models/bench/fixtures.json в git
    ids = [f['id'] for f in fx]
    assert ids == ['smoke', 'code', 'summarize'], ids
    for f in fx:
        assert f['prompt'] and f['max_tokens'] > 0 and f['temperature'] == 0.0
    assert mb.get_fixture('code', BASE)['id'] == 'code'
    assert mb.get_fixture('nope', BASE) is None
    fallback = mb.load_fixtures('/nonexistent-dir-xyz')
    assert [f['id'] for f in fallback] == ['smoke', 'code', 'summarize']


def test_run_bench_ollama_ndjson_via_transport(env):
    def stream():
        yield b'{"message":{"role":"assistant","content":"O"},"done":false}\n'
        time.sleep(0.02)
        yield b'{"message":{"content":"K"},"done":false}\n'
        time.sleep(0.01)
        yield b'{"message":{"content":""},"done":true,"done_reason":"stop"}\n'
    entry = mb.run_bench('ollama', 'fake:1b', base_url='http://127.0.0.1:11434',
                         fixture_id='smoke', transport=lambda url, body, headers, timeout: stream(), data_dir=_data_models(env))
    assert entry['ok'] is True and entry['tokens'] == 2 and entry['finish_reason'] == 'stop'
    assert entry['ttft_sec'] is not None and entry['ttft_sec'] >= 0 and entry['elapsed_sec'] > 0
    assert entry['tps'] is not None and entry['tps'] > 0
    assert entry['fixture_id'] == 'smoke' and entry['prompt_sha256']
    # история: envelope + запись
    raw = json.loads(open(mb.history_path(_data_models(env)), encoding='utf-8').read())
    assert raw['owner'] == 'core/models/bench' and raw['schema_version'] == 1 and len(raw['data']['history']) == 1
    view = mb.bench_view(data_dir=_data_models(env))
    assert view['history'][0]['model'] == 'fake:1b' and view['load_error'] == ''
    # OBS-01 метрики
    snap = obs.snapshot_metrics()
    assert any(k.startswith('models.bench.runs') for k in snap.get('counters', {}))
    assert any(e['kind'] == 'models.bench.run' for e in obs.query(limit=100))
    assert 'models.bench.tps.last' in snap.get('gauges', {})


def test_run_bench_openai_sse_via_transport(env):
    sse = iter([
        b'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n',
        b'data: {"choices":[{"delta":{"content":"lo"}}]}\n\n',
        b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n',
        b'data: [DONE]\n\n',
    ])
    entry = mb.run_bench('lmstudio', 'fake-lm', base_url='http://127.0.0.1:1234/v1',
                         fixture_id='summarize', transport=lambda url, body, headers, timeout: sse, data_dir=_data_models(env))
    assert entry['ok'] and entry['tokens'] == 2 and entry['finish_reason'] == 'stop'
    assert entry['provider'] == 'lmstudio'


def test_run_bench_error_recorded_not_raised(env):
    def boom(url, body, headers, timeout):
        raise RuntimeError('connection refused')
        yield
    entry = mb.run_bench('ollama', 'down:1b', base_url='http://127.0.0.1:9',
                         transport=boom, data_dir=_data_models(env))
    assert entry['ok'] is False and 'connection refused' in entry['error']
    hist, err = mb.list_history(data_dir=_data_models(env))
    assert err == '' and hist[0]['ok'] is False
    assert mb.run_bench('ollama', '', base_url='http://127.0.0.1:9', data_dir=_data_models(env))['ok'] is False
    assert mb.run_bench('groq', 'x', data_dir=_data_models(env))['ok'] is False  # не local provider
    # SSRF: metadata-адрес отклоняется
    r = mb.run_bench('ollama', 'm', base_url='http://169.254.169.254/latest', transport=lambda *a: iter([]), data_dir=_data_models(env))
    assert r['ok'] is False and 'SSRF' in r['error']


def test_history_fail_closed_unknown_schema(env):
    mb.record_history({'ts': 't', 'ok': True}, data_dir=_data_models(env))
    path = mb.history_path(_data_models(env))
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(storage_envelope('core/models/bench', {'history': []}, schema_version=99), f)
    assert mb.record_history({'ts': 't2', 'ok': True}, data_dir=_data_models(env)) is False
    raw = json.loads(open(path, encoding='utf-8').read())
    assert raw['schema_version'] == 99
    _hist, err = mb.list_history(data_dir=_data_models(env))
    assert 'UNKNOWN_SCHEMA' in err


def test_history_cap(env):
    for i in range(mb.HISTORY_CAP + 10):
        mb.record_history({'ts': 't%d' % i, 'ok': True}, data_dir=_data_models(env))
    raw = json.loads(open(mb.history_path(_data_models(env)), encoding='utf-8').read())
    assert len(raw['data']['history']) == mb.HISTORY_CAP


# ---------------------------------------------------------------- e2e REST (fake ollama server)

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


class _ChatHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        assert self.path == '/api/chat'
        length = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(length)
        assert b'"stream": true' in body or b'"stream":true' in body
        lines = [
            b'{"message":{"role":"assistant","content":"O"},"done":false}\n',
            b'{"message":{"content":"K"},"done":true,"done_reason":"stop"}\n',
        ]
        payload = b''.join(lines)
        self.send_response(200)
        self.send_header('Content-Type', 'application/x-ndjson')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@pytest.fixture()
def fake_ollama():
    srv = ThreadingHTTPServer(('127.0.0.1', 0), _ChatHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield 'http://127.0.0.1:%d' % srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def test_bench_api_e2e(env, fake_ollama, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api import ALL_ROUTERS
    from api.shared import local_origin_guard
    from core.plugins.routes import plugin_router
    import api.shared as shared
    import api.routes_providers as rprov

    cfg_path = os.path.join(str(env), 'settings.json')
    with open(cfg_path, 'w', encoding='utf-8') as f:
        json.dump({'ollama_url': fake_ollama}, f)
    monkeypatch.setattr(shared, 'CONFIG', cfg_path)
    monkeypatch.setattr(rprov, 'CONFIG', cfg_path)
    monkeypatch.setattr(rprov, 'load_cfg', lambda: json.load(open(cfg_path, encoding='utf-8')))

    app = FastAPI(title='drmAIcu lane28 bench e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    c = TestClient(_LoopbackClient(app), base_url='http://localhost:8080')

    r = c.get('/api/models/bench')
    assert r.status_code == 200 and r.json()['success']
    assert [f['id'] for f in r.json()['fixtures']][:1] == ['smoke']
    assert isinstance(r.json()['history'], list)

    # POST без Origin → 403; без model → 400
    assert c.post('/api/models/bench/run', json={'model': 'fake:1b'}).status_code == 403
    r = c.post('/api/models/bench/run', json={'model': ''}, headers=GOOD_ORIGIN)
    assert r.status_code == 400

    # валидный запуск против fake-сервера
    r = c.post('/api/models/bench/run', json={'provider': 'ollama', 'model': 'fake:1b', 'fixture_id': 'smoke'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True, r.text
    e = r.json()['entry']
    assert e['ok'] and e['tokens'] == 2 and e['provider'] == 'ollama' and e['model'] == 'fake:1b'
    assert e['ttft_sec'] is not None and e['tps'] and e['tps'] > 0
    r = c.get('/api/models/bench')
    assert any(h['model'] == 'fake:1b' and h['ok'] for h in r.json()['history'])
