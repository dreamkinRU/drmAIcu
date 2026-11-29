# -*- coding: utf-8 -*-
"""Lane21 ROUTER-TASK (issue #146, §8.6): R-093 / ROUTE-02 — роутинг по типу задачи.

- TASK_KINDS += stt/tts/screen (screen -> vision, R-086); task_kinds() — read-only список типов.
- lookup по kind: stt/tts -> локальные модели (local-first ADR-09), screen -> vision; allow_cloud=False исключает cloud.
- merge из core/model_registry: purposes -> capabilities, size_gb -> VRAM-лимит (lazy read-only).
- simulate(task) — read-only decision + reason trace (scores + skipped why), без записи stats/obs/matrix.json.
- REST: GET /api/router/tasks (read-only, overview per kind), POST /api/router/simulate (origin-guard, trace).

Запуск: python -m pytest tests/test_router_matrix_task.py -q
Без реальных облачных вызовов.
"""
import json
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import core.model_registry as MR  # noqa: E402
import core.obs as obs  # noqa: E402
import core.router as R  # noqa: E402
from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
from core.router.matrix import TASK_KINDS, _model_key  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


@pytest.fixture()
def router_env(tmp_path):
    obs.reset()
    R.configure(str(tmp_path))
    MR.configure(str(tmp_path))
    yield tmp_path
    R.reset()
    MR.reset()
    obs.reset()


class _LoopbackClient:
    """ASGI-shim: клиент как 127.0.0.1 (см. tests/test_router_api.py)."""

    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def _build_app():
    app = FastAPI(title='drmAIcu router-task e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture()
def client(tmp_path):
    obs.reset()
    R.configure(str(tmp_path))
    MR.configure(str(tmp_path))
    yield TestClient(_build_app(), base_url='http://localhost:8080'), tmp_path
    R.reset()
    MR.reset()
    obs.reset()


# ---------------------------------------------------------------- task kinds

def test_task_kinds_include_stt_tts_screen():
    for k in ('chat', 'vision', 'code', 'stt', 'tts', 'screen'):
        assert k in TASK_KINDS
    info = {t['kind']: t for t in R.task_kinds()}
    assert info['screen']['required_capabilities'] == ['vision'], 'screen роутится через vision (R-086)'
    assert info['stt']['required_capabilities'] == ['stt']
    assert info['tts']['required_capabilities'] == ['tts']
    assert info['code']['required_capabilities'] == ['code']


def test_lookup_stt_tts_prefer_local(router_env):
    m = R.get_matrix()
    d_stt = m.lookup({'kind': 'stt'})
    assert d_stt['provider'] == 'ollama' and 'whisper' in d_stt['model'], d_stt
    assert 'local-first' in d_stt['reason'] and 'capabilities=stt' in d_stt['reason']
    d_tts = m.lookup({'kind': 'tts'})
    assert d_tts['provider'] == 'ollama' and 'kokoro' in d_tts['model'], d_tts
    assert 'capabilities=tts' in d_tts['reason']


def test_lookup_screen_routes_via_vision_and_allow_cloud_opt_in(router_env):
    m = R.get_matrix()
    d = m.lookup({'kind': 'screen'})
    # локальной vision-модели в дефолтах нет -> cloud vision (gemini), allow_cloud по умолчанию разрешён
    assert d['provider'] == 'gemini' and 'vision' in d['reason'], d
    d2 = m.lookup({'kind': 'screen', 'allow_cloud': False})
    assert d2['model'] == '' and d2['candidates'] == 0, d2
    assert 'cloud:opt-in(ADR-09)' in d2['reason']


def test_lookup_unknown_kind_still_defaults_to_chat(router_env):
    d = R.get_matrix().lookup({'kind': 'frobnicate-zzz'})
    assert d['provider'] == 'ollama', d


def test_lookup_stt_allow_cloud_false_keeps_local(router_env):
    d = R.get_matrix().lookup({'kind': 'stt', 'allow_cloud': False})
    assert d['provider'] == 'ollama' and 'whisper' in d['model'], d


# ---------------------------------------------------------------- registry merge

def test_registry_purposes_and_size_gb_used_as_vram(router_env):
    m = R.get_matrix()
    reg = MR.get_registry()
    reg.upsert('ollama', 'my-stt-x', purposes=['stt'], size_gb=2.0, source='test')
    m.register_model('ollama', 'my-stt-x', capabilities=['chat'])  # без vram/caps stt в самой matrix
    # purposes из реестра расширяют capabilities -> модель подходит под kind=stt
    m.set_vram_free_gb(3.0)
    d = m.lookup({'kind': 'stt'})
    assert d['model'] == 'my-stt-x', d  # whisper-large-v3 (3+1=4 > 3) отсекается VRAM, my-stt-x (2+1=3 <= 3) проходит
    # size_gb из реестра — VRAM-лимит: при 2.5 GB обе stt-модели отсекаются
    m.set_vram_free_gb(2.5)
    d2 = m.lookup({'kind': 'stt'})
    assert d2['candidates'] == 0 and 'vram' in d2['reason'], d2
    entry = next(x for x in m.list_models() if x['model'] == 'my-stt-x')
    assert entry['purposes'] == ['stt'] and entry['vram_gb'] == 2.0
    assert 'stt' in entry['capabilities']


# ---------------------------------------------------------------- simulate (read-only trace)

def test_simulate_returns_trace_and_does_not_mutate(router_env):
    m = R.get_matrix()
    before_stats = m.stats()
    path = os.path.join(str(router_env), 'data', 'router', 'matrix.json')
    before_file = open(path, encoding='utf-8').read() if os.path.isfile(path) else None
    sim = m.simulate({'kind': 'code', 'context_tokens': 4096})
    assert sim['decision']['provider'] == 'ollama' and sim['decision']['model']
    assert sim['task']['kind'] == 'code' and sim['task']['context_tokens'] == 4096
    assert sim['latency_ms'] <= 5
    trace = sim['trace']
    assert trace and trace[0]['selected'] is True
    assert trace[0]['key'] == _model_key(sim['decision']['provider'], sim['decision']['model'])
    assert any(t.get('skipped') and t['why'] == 'capability' for t in trace)
    # read-only: stats/obs/file не менялись
    assert m.stats()['lookups'] == before_stats['lookups']
    assert 'router.lookup' not in obs.snapshot_metrics()['counters']
    after_file = open(path, encoding='utf-8').read() if os.path.isfile(path) else None
    assert before_file == after_file


def test_simulate_trace_shows_vram_and_opt_in_skips(router_env):
    m = R.get_matrix()
    m.set_vram_free_gb(1.0)
    sim = m.simulate({'kind': 'chat', 'allow_cloud': False})
    whys = {t.get('why') for t in sim['trace'] if t.get('skipped')}
    assert 'vram' in whys, whys
    assert 'cloud:opt-in(ADR-09)' in whys, whys
    # локальные провайдеры с неизвестным VRAM (None, OBS-01 "unsupported != 0") проходят fail-open
    assert sim['decision']['provider'] == 'ollama' or sim['decision']['candidates'] >= 1
    assert sim['decision']['latency_ms'] <= 5


# ---------------------------------------------------------------- REST e2e

def test_tasks_endpoint_read_only_with_overview(client):
    c, _ = client
    r = c.get('/api/router/tasks')  # read-only: без Origin
    assert r.status_code == 200 and r.json()['success'] is True
    body = r.json()
    kinds = [t['kind'] for t in body['tasks']]
    for k in ('chat', 'vision', 'code', 'stt', 'tts', 'screen'):
        assert k in kinds
    assert body['policy'].get('local_first') is True
    ov = {o['kind']: o for o in body['overview']}
    assert ov['stt']['decision']['provider'] == 'ollama'
    assert 'whisper' in ov['stt']['decision']['model']
    assert ov['screen']['required_capabilities'] == ['vision']
    assert ov['screen']['decision']['provider'] == 'gemini'


def test_simulate_requires_origin_and_returns_trace(client):
    c, _ = client
    r = c.post('/api/router/simulate', json={'task': {'kind': 'code'}})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    r = c.post('/api/router/simulate', json={'task': {'kind': 'code', 'context_tokens': 4096}}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    body = r.json()
    assert body['decision']['provider'] == 'ollama' and body['decision']['latency_ms'] <= 5
    assert body['trace'][0]['selected'] is True
    assert any(t.get('skipped') for t in body['trace'])
    # simulate не пишит stats: счётчик router.lookup не вырос
    assert 'router.lookup' not in obs.snapshot_metrics()['counters']


def test_matrix_endpoint_entries_have_purposes(client):
    c, _ = client
    r = c.get('/api/router/matrix')
    assert r.status_code == 200
    models = r.json()['models']
    assert all('purposes' in m for m in models)
    whisper = next(m for m in models if 'whisper' in m['model'])
    assert 'stt' in whisper['capabilities']
    assert 'task_kinds' in r.json()['stats']
