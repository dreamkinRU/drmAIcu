# -*- coding: utf-8 -*-
"""Lane4 SCREEN-AUTO (issue #107, R-048/R-049): e2e REST-тесты api/routes_screen_auto.py (slim-окружение, без nicegui).

То же wiring, что в main.py: FastAPI() + local_origin_guard + plugin_router + ALL_ROUTERS (теперь со screen_auto_router).
TestClient (httpx) + loopback-shim клиента. UIA/input/capture/vision/gateway — фейки через monkeypatch
routes_screen_auto._engine/_auto/_gate; engine — настоящий CapabilityGateway (R-018), чтобы пройти
WRITE → confirmation_required → token → done и CRITICAL → token. Без скачиваний моделей/экрана.
Сценарии: read-only status/capabilities/metrics/journal; mutating POST без Origin → 403 origin_required;
с валидным loopback-Origin → 200; action/batch/gate-check/abort; метрики screen.* видны в audit.
"""
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from api import routes_screen_auto as _rsa  # noqa: E402
from core import obs as _obs  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
from core.screen import automation as _auto  # noqa: E402
from core.screen import gate as _gate  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu screen-auto e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


class FakeInput:
    name = 'fake-input'

    def __init__(self):
        self.calls = []

    def size(self):
        return (1920, 1080)

    def click(self, x, y, button='left'):
        self.calls.append(('click', x, y, button))

    def double_click(self, x, y, button='left'):
        self.calls.append(('double_click', x, y, button))

    def move(self, x, y):
        self.calls.append(('move', x, y))

    def drag(self, x, y, to_x, to_y):
        self.calls.append(('drag', x, y, to_x, to_y))

    def scroll(self, amount, x=None, y=None):
        self.calls.append(('scroll', amount))

    def typewrite(self, text, interval=0.01):
        self.calls.append(('type', len(text)))

    def hotkey(self, keys):
        self.calls.append(('hotkey', tuple(keys)))

    def press(self, key):
        self.calls.append(('press', key))

    def set_clipboard(self, text):
        self.calls.append(('clip_set', len(text)))

    def get_clipboard(self):
        return 'x'


def fake_capture(monitor=0):
    return {'png': b'\x89PNG-fake', 'width': 1920, 'height': 1080, 'at': '2026-11-28T00:00:00Z'}


def vision_match(image_png, prompt, model=None):
    return {'text': '{"target_found": true, "wrong_element": false}',
            'elements': [{'name': 'Сохранить', 'bbox': [100, 100, 200, 140], 'confidence': 0.95}],
            'model': 'qwen2-vl-fake', 'vram_mb': 1234}


class FakeEngine:
    """Engine-стаб с настоящим CapabilityGateway (R-018): screen.* регистрирует OSAutomation."""

    def __init__(self, auto):
        import agent_engine
        self.gateway = agent_engine.CapabilityGateway()
        auto.register_capabilities(self.gateway)

    def execute_capability(self, capability_id, params=None, confirmation_token=None):
        return self.gateway.execute(capability_id, params=params, confirmation_token=confirmation_token)

    def decide_capability_confirmation(self, cid, approve):
        return self.gateway.decide(cid, approve)


@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    _obs.reset()
    auto = _auto.OSAutomation(
        input_backend=FakeInput(), uia=None, capture_fn=fake_capture, vision_fn=vision_match,
        gate=_gate.VisualGate(capture_fn=fake_capture, vision_fn=vision_match),
        journal_path=str(tmp_path / 'automation.jsonl'), min_interval_sec=0,
    )
    engine = FakeEngine(auto)
    monkeypatch.setattr(_rsa, '_engine', lambda: engine)
    monkeypatch.setattr(_rsa, '_auto', lambda: auto)
    monkeypatch.setattr(_rsa, '_gate', lambda: auto._gate_obj())
    yield auto


def test_router_registered():
    from api.routes_screen_auto import router
    paths = {r.path for r in router.routes}
    for p in ('/api/screen-auto/status', '/api/screen-auto/capabilities', '/api/screen-auto/metrics',
              '/api/screen-auto/journal', '/api/screen-auto/action', '/api/screen-auto/batch',
              '/api/screen-auto/gate/check', '/api/screen-auto/abort'):
        assert p in paths, p


def test_status_read_only(client):
    r = client.get('/api/screen-auto/status')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['autonomous'] is False
    assert set(data['backends']) == {'pyautogui', 'pyperclip', 'uia_comtypes', 'win32api', 'xdotool', 'capture', 'vision'}
    assert data['screen']['width'] == 1920 and data['screen']['height'] == 1080
    ids = {c['id'] for c in data['capabilities']}
    assert 'screen.click' in ids and 'screen.delete' in ids and 'screen.batch' in ids
    assert data['gate']['target_success_rate_min'] == 0.6
    assert data['limits']['max_batch_steps'] == 50
    assert 'ram' in data['resources'] and 'vram' in data['resources']


def test_capabilities_read_only(client):
    r = client.get('/api/screen-auto/capabilities')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and len(data['capabilities']) >= 10
    by_id = {c['id']: c for c in data['capabilities']}
    assert by_id['screen.click']['policy'] == 'confirm'
    assert by_id['screen.delete']['policy'] == 'critical' and by_id['screen.delete']['level'] == 'critical'


def test_metrics_read_only_with_targets(client):
    r = client.get('/api/screen-auto/metrics')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['targets']['computer_use_success_rate_min'] == 0.6
    assert isinstance(data['counters'], dict) and isinstance(data['events'], list)
    assert 'gate' in data and 'success_rate' in data['gate']


def test_journal_read_only(client):
    r = client.get('/api/screen-auto/journal?limit=10')
    assert r.status_code == 200
    assert r.json()['success'] is True and isinstance(r.json()['journal'], list)


def test_mutating_rejected_without_origin(client):
    for path, payload in (('/api/screen-auto/action', {'action': 'click', 'params': {'x': 1, 'y': 1}}),
                          ('/api/screen-auto/batch', {'steps': []}),
                          ('/api/screen-auto/gate/check', {'step': {'action': 'click'}}),
                          ('/api/screen-auto/abort', {})):
        r = client.post(path, json=payload)
        assert r.status_code == 403 and r.json()['code'] == 'origin_required', path


def test_action_unknown_rejected(client):
    r = client.post('/api/screen-auto/action', json={'action': 'fly'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'invalid_action'
    assert 'screen.click' in r.json()['known']


def test_action_write_confirmation_flow(client, _isolate):
    auto = _isolate
    r = client.post('/api/screen-auto/action', json={'action': 'click', 'params': {'x': 7, 'y': 8}}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['status'] == 'confirmation_required' and data['capability'] == 'screen.click'
    cid = data['confirmation']['id']
    assert auto._input_backend.calls == []
    r2 = client.post('/api/screen-auto/action',
                     json={'action': 'click', 'params': {'x': 7, 'y': 8}, 'confirmation_token': cid},
                     headers=GOOD_ORIGIN)
    assert r2.status_code == 200
    done = r2.json()
    assert done['success'] is True and done['action'] == 'click' and done['point'] == [7, 8]
    assert auto._input_backend.calls == [('click', 7, 8, 'left')]
    r3 = client.post('/api/screen-auto/action',
                     json={'action': 'click', 'params': {'x': 7, 'y': 8}, 'confirmation_token': cid},
                     headers=GOOD_ORIGIN)
    assert r3.json()['code'] == 'confirmation_invalid'  # single-use token


def test_action_critical_delete_requires_token(client, _isolate):
    auto = _isolate
    r = client.post('/api/screen-auto/action', json={'action': 'delete', 'params': {'target': 'Сохранить'}},
                    headers=GOOD_ORIGIN)
    assert r.json()['status'] == 'confirmation_required' and r.json()['permission'] == 'critical'
    cid = r.json()['confirmation']['id']
    r2 = client.post('/api/screen-auto/action',
                     json={'action': 'delete', 'params': {'target': 'Сохранить'}, 'confirmation_token': cid},
                     headers=GOOD_ORIGIN)
    done = r2.json()
    assert done['success'] is True and done['gate']['allowed'] is True
    assert ('press', 'delete') in auto._input_backend.calls


def test_batch_requires_confirmation(client):
    steps = [{'action': 'click', 'params': {'x': 1, 'y': 1}}, {'action': 'type', 'params': {'text': 'ok'}}]
    r = client.post('/api/screen-auto/batch', json={'steps': steps}, headers=GOOD_ORIGIN)
    assert r.json()['status'] == 'confirmation_required' and r.json()['capability'] == 'screen.batch'
    cid = r.json()['confirmation']['id']
    r2 = client.post('/api/screen-auto/batch', json={'steps': steps, 'confirmation_token': cid}, headers=GOOD_ORIGIN)
    done = r2.json()
    assert done['success'] is True and done['completed'] == 2 and done['total'] == 2


def test_batch_invalid_steps(client):
    r = client.post('/api/screen-auto/batch', json={'steps': 'nope'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'invalid_params'


def test_gate_check_endpoint(client):
    r = client.post('/api/screen-auto/gate/check',
                    json={'step': {'action': 'click', 'target': 'Сохранить', 'critical': False}},
                    headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['verdict']['allowed'] is True
    assert data['verdict']['coords'] == [150, 120]
    r_bad = client.post('/api/screen-auto/gate/check', json={'step': {}}, headers=GOOD_ORIGIN)
    assert r_bad.status_code == 400 and r_bad.json()['code'] == 'invalid_params'


def test_abort_endpoint(client, _isolate):
    auto = _isolate
    r = client.post('/api/screen-auto/abort', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True and r.json()['aborted'] is True
    assert auto.abort_set() is True
    auto.clear_abort()


def test_metrics_seen_after_action(client, _isolate):
    r = client.post('/api/screen-auto/action', json={'action': 'click', 'params': {'x': 1, 'y': 2}}, headers=GOOD_ORIGIN)
    cid = r.json()['confirmation']['id']
    client.post('/api/screen-auto/action',
                json={'action': 'click', 'params': {'x': 1, 'y': 2}, 'confirmation_token': cid}, headers=GOOD_ORIGIN)
    m = client.get('/api/screen-auto/metrics').json()
    assert m['counters'].get('screen.action:action=click,result=ok') == 1
    assert 'screen.action.last_ms' in m['gauges']
    j = client.get('/api/screen-auto/journal').json()
    assert j['journal'] and j['journal'][-1]['action'] == 'click'
