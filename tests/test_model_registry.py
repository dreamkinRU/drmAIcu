# -*- coding: utf-8 -*-
"""lane17 LOCAL-CORE (issue #137): R-072 (LOC-05) модельный реестр — unit-тесты core/model_registry.py
+ e2e REST /api/models/registry/*.

- upsert/touch: размер, квант, последнее использование (last_used_at/usage_count/total_tokens), назначения
  (purposes: chat/vision/stt/tts/code — неизвестные отбрасываются, порядок канонический);
- персистентность data/models/registry.json — STORAGE_CONTRACT §8.1 envelope (owner 'core/model_registry',
  schema_version=1, atomic_write_json), fail closed на unknown schema (файл НЕ перезаписывается);
- sync_probe из probe локального сервера; remove; stats;
- e2e: GET 200 read-only; POST без Origin -> 403 origin_required, с loopback-Origin -> 200; SSRF нет (здесь URL нет).

Запуск: python -m pytest tests/test_model_registry.py -q
"""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import core.obs as obs  # noqa: E402
import core.router as R  # noqa: E402
from core import model_registry as mr  # noqa: E402
from core import providers_profile as pp  # noqa: E402
from guards import storage_envelope  # noqa: E402


@pytest.fixture()
def reg_env(tmp_path):
    obs.reset()
    R.configure(str(tmp_path))
    mr.configure(str(tmp_path))
    yield tmp_path
    mr.reset()
    R.reset()
    obs.reset()


def _reg_path(tmp_path):
    return os.path.join(str(tmp_path), 'data', 'models', 'registry.json')


# ---------------------------------------------------------------- CRUD / persistence

def test_upsert_persists_envelope_and_reloads(reg_env):
    reg = mr.get_registry()
    res = reg.upsert('ollama', 'qwen2.5-coder:7b', size_gb=4.7, quant='Q4_K_M', purposes=['code', 'chat', 'zzz'], source='manual')
    assert res['saved'] is True
    entry = res['entry']
    assert entry['purposes'] == ['chat', 'code'], 'канонический порядок MODEL_PURPOSES, неизвестные отброшены'
    assert entry['kind'] == 'local' and entry['quant'] == 'q4_k_m'
    path = _reg_path(reg_env)
    raw = json.loads(open(path, encoding='utf-8').read())
    assert raw['owner'] == 'core/model_registry' and raw['schema_version'] == 1
    assert 'ollama/qwen2.5-coder:7b' in raw['data']['models']
    reg2 = mr.ModelRegistry(os.path.join(str(reg_env), 'data', 'models'))
    assert reg2.get('ollama', 'qwen2.5-coder:7b')['size_gb'] == 4.7


def test_touch_updates_last_used_and_counters(reg_env):
    reg = mr.get_registry()
    e1 = reg.touch('lmstudio', 'qwen-7b', tokens=100)
    e2 = reg.touch('lmstudio', 'qwen-7b', tokens=50)
    assert e2['usage_count'] == 2 and e2['total_tokens'] == 150
    assert e2['last_used_at'] and e2['last_used_at'] >= e1['last_used_at']
    assert e2['source'] == 'engine'
    assert reg.touch('', 'x') is None


def test_unknown_schema_fail_closed_no_overwrite(reg_env):
    reg = mr.get_registry()
    reg.upsert('ollama', 'm1')
    path = _reg_path(reg_env)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(storage_envelope('core/model_registry', {'models': {}}, schema_version=99), f)
    reg2 = mr.ModelRegistry(os.path.join(str(reg_env), 'data', 'models'))
    assert 'UNKNOWN_SCHEMA' in reg2._load_error
    res = reg2.upsert('ollama', 'm2')
    assert res['saved'] is False
    raw = json.loads(open(path, encoding='utf-8').read())
    assert raw['schema_version'] == 99, 'fail closed: файл с unknown schema не перезаписывается'


def test_sync_probe_and_remove_and_stats(reg_env):
    reg = mr.get_registry()
    added = reg.sync_probe('ollama', [
        {'model': 'qwen2.5-coder:7b', 'size_gb': 5.0},
        {'model': 'qwen2-vl-7b', 'size_gb': 6.0},
        {'model': '', 'size_gb': 1.0},
    ])
    assert len(added) == 2
    vl = reg.get('ollama', 'qwen2-vl-7b')
    assert vl['source'] == 'probe' and vl['size_gb'] == 6.0 and 'vision' in vl['purposes']
    coder = reg.get('ollama', 'qwen2.5-coder:7b')
    assert 'code' in coder['purposes'] and coder['quant'] is None or coder['quant']
    st = reg.stats()
    assert st['models'] == 2 and st['local_models'] == 2 and st['total_size_gb'] == 11.0
    assert st['purposes']['vision'] == 1 and st['purposes']['code'] == 1
    r = reg.remove('ollama', 'qwen2-vl-7b')
    assert r['removed'] and r['saved'] and reg.get('ollama', 'qwen2-vl-7b') is None
    assert reg.remove('ollama', 'nope')['removed'] is False


def test_guess_helpers_shared_with_profile():
    assert pp.guess_quant('model-fp8') == 'FP8'
    assert set(pp.MODEL_PURPOSES) == {'chat', 'vision', 'stt', 'tts', 'code'}


# ---------------------------------------------------------------- e2e REST /api/models/registry/*

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


class _TagsHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({'models': [{'name': 'fake-coder:3b', 'size': 2 * 1073741824}]}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def fake_server():
    srv = ThreadingHTTPServer(('127.0.0.1', 0), _TagsHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield 'http://127.0.0.1:%d' % srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def test_registry_api_e2e(reg_env, fake_server, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api import ALL_ROUTERS
    from api.shared import local_origin_guard
    from core.plugins.routes import plugin_router
    import api.shared as shared
    import api.routes_providers as rprov
    import agent_engine as AE

    cfg_path = os.path.join(str(reg_env), 'settings.json')
    with open(cfg_path, 'w', encoding='utf-8') as f:
        json.dump({'ollama_url': fake_server}, f)
    monkeypatch.setattr(shared, 'CONFIG', cfg_path)
    monkeypatch.setattr(rprov, 'CONFIG', cfg_path)
    monkeypatch.setattr(rprov, 'load_cfg', lambda: json.load(open(cfg_path, encoding='utf-8')))
    rprov.get_engine = lambda: AE.AgentEngine({'ollama_url': fake_server}, log_callback=lambda *a, **k: None)

    app = FastAPI(title='drmAIcu lane17 registry e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    c = TestClient(_LoopbackClient(app), base_url='http://localhost:8080')

    r = c.get('/api/models/registry')
    assert r.status_code == 200 and r.json()['success'] and isinstance(r.json()['registry'], list)

    r = c.post('/api/models/registry/upsert', json={'provider': 'ollama', 'model': 'm1'})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'

    r = c.post('/api/models/registry/upsert', json={'provider': 'ollama', 'model': 'fake-coder:3b', 'purposes': ['chat', 'code']}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] and r.json()['entry']['purposes'] == ['chat', 'code']

    r = c.post('/api/models/registry/touch', json={'provider': 'ollama', 'model': 'fake-coder:3b', 'tokens': 42}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['entry']['usage_count'] == 1 and r.json()['entry']['total_tokens'] == 42

    r = c.post('/api/models/registry/touch', json={'provider': '', 'model': ''}, headers=GOOD_ORIGIN)
    assert r.status_code == 400

    # probe -> sync в реестр + matrix
    r = c.post('/api/providers/probe', json={'provider': 'ollama', 'timeout': 2.0}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] and r.json()['ok']
    r = c.get('/api/models/registry')
    j = r.json()
    assert any(e['model'] == 'fake-coder:3b' and e['size_gb'] == 2.0 and e['source'] == 'probe' for e in j['registry']), j['registry']
    assert j['registry_stats']['models'] >= 1
    assert any(m['model'] == 'fake-coder:3b' for m in j['matrix_models']), 'matrix тоже пополнилась'

    r = c.post('/api/models/registry/remove', json={'provider': 'ollama', 'model': 'fake-coder:3b'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['removed'] is True
    r = c.get('/api/models/registry')
    assert not any(e['model'] == 'fake-coder:3b' for e in r.json()['registry'])
