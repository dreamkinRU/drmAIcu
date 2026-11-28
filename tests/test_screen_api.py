# -*- coding: utf-8 -*-
"""Lane4 SCREEN-CAP (issue #106, R-046/R-047): e2e REST-тесты api/routes_screen.py (slim-окружение, без nicegui).

Тот же wiring, что в main.py: FastAPI() + local_origin_guard + plugin_router + ALL_ROUTERS (теперь со screen_router).
TestClient (httpx) + loopback-shim клиента. capture/vision/ocr — фейки через monkeypatch модулей core.screen.*;
store SCREEN_DIR/SHOTS_DIR -> tmp_path. Без скачивания моделей.
Сценарии: read-only status/models/metrics/journal/shots/shot; mutating POST без Origin -> 403 origin_required;
с валидным loopback-Origin -> 200 (capture/describe/ocr); валидация 400; security/audit видит mutating screen-роуты.
"""
import base64
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core import obs as _obs  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
import core.screen as _screen  # noqa: E402
from core.screen import capture as _cap  # noqa: E402
from core.screen import ocr as _ocr  # noqa: E402
from core.screen import vision as _vision  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

PNG = _cap.encode_png_rgb(bytes(range(4 * 2 * 3)), 4, 2)


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu screen e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


def _fake_capture(monitor=0, cache=True, **kw):
    return {'png': PNG, 'width': 4, 'height': 2, 'at': '2026-11-28T12:00:00.000Z',
            'monitor': int(monitor or 0), 'backend': 'fake', 'bytes': len(PNG),
            'cache_path': 'shots/shot_fake.png' if cache else None}


def _fake_describe(image_png, prompt, model=None):
    return {'text': 'окно с кнопкой', 'elements': [{'label': 'ОК', 'role': 'button', 'bbox': [0.1, 0.2, 0.3, 0.4]}],
            'model': model or 'qwen2-vl-2b-instruct', 'vram_mb': 4096, 'tier': 'small', 'elapsed_ms': 42.0, 'raw': ''}


def _fake_ocr(image_png, langs=None, engine=None):
    return {'text': 'Привет мир', 'engine': engine or 'tesseract', 'langs': langs or 'rus+eng',
            'boxes': [{'text': 'Привет', 'conf': 96.5, 'left': 1, 'top': 2, 'width': 30, 'height': 10, 'line': 1}],
            'words': 2, 'elapsed_ms': 11.0}


@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    _obs.reset()
    monkeypatch.setattr(_screen, 'SCREEN_DIR', str(tmp_path))
    monkeypatch.setattr(_cap, 'SHOTS_DIR', str(tmp_path / 'shots'))
    monkeypatch.setattr(_cap, 'capture', _fake_capture)
    monkeypatch.setattr(_vision, 'describe', _fake_describe)
    monkeypatch.setattr(_ocr, 'ocr', _fake_ocr)
    monkeypatch.setattr(_vision, 'ollama_models', lambda *a, **k: ['qwen2-vl-2b-instruct'])
    monkeypatch.setattr(_cap, 'backends_available', lambda: {'mss': False, 'pillow': False, 'pyautogui': False})
    monkeypatch.setattr(_ocr, 'engine_available', lambda e: e == 'tesseract')
    yield tmp_path


def test_screen_router_registered():
    from api.routes_screen import router
    paths = {r.path for r in router.routes}
    for p in ('/api/screen/status', '/api/screen/models', '/api/screen/metrics', '/api/screen/journal',
              '/api/screen/shots', '/api/screen/shot',
              '/api/screen/capture', '/api/screen/describe', '/api/screen/ocr'):
        assert p in paths, p


def test_status_read_only(client):
    r = client.get('/api/screen/status')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['backends']['tesseract'] is True
    assert data['backends']['ollama_vision_models'] == ['qwen2-vl-2b-instruct']
    assert 'ram' in data['resources'] and 'vram' in data['resources']
    assert 'small' in data['vision_tiers'] and 'large' in data['vision_tiers']
    assert data['ocr_engines'] == ['tesseract', 'paddleocr']


def test_models_read_only(client):
    r = client.get('/api/screen/models')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['catalog'].get('vision', {}).get('tiers')
    kinds = {m['kind'] for m in data['models']}
    assert {'vision', 'ocr'} <= kinds


def test_metrics_read_only_with_targets(client):
    r = client.get('/api/screen/metrics')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['targets']['vram_budget_utilization_max'] == 0.85
    assert data['targets']['ocr_cer_max_ru_en'] == 0.10
    assert isinstance(data['counters'], dict) and isinstance(data['events'], list)


def test_journal_and_shots_read_only(client):
    assert client.get('/api/screen/journal?limit=10').json()['success'] is True
    assert client.get('/api/screen/shots').json()['success'] is True


def test_shot_404_when_cache_empty_then_200_png(client, tmp_path):
    r = client.get('/api/screen/shot')
    assert r.status_code == 404 and r.json()['code'] == 'no_shots'
    shots_dir = tmp_path / 'shots'
    shots_dir.mkdir(parents=True, exist_ok=True)
    (shots_dir / 'shot_2026-11-28T12-00-00-000Z.png').write_bytes(PNG)
    r2 = client.get('/api/screen/shot')
    assert r2.status_code == 200
    assert r2.headers['content-type'] == 'image/png'
    assert r2.content.startswith(_cap.PNG_SIG)


def test_mutating_screen_rejected_without_origin(client):
    for path, payload in (('/api/screen/capture', {'monitor': 0}),
                          ('/api/screen/describe', {'prompt': 'что на экране?'}),
                          ('/api/screen/ocr', {})):
        r = client.post(path, json=payload)
        assert r.status_code == 403, path
        assert r.json()['code'] == 'origin_required', path


def test_capture_ok_with_local_origin(client):
    r = client.post('/api/screen/capture', json={'monitor': 0, 'cache': True}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['correlation_id']
    assert base64.b64decode(data['png_b64']).startswith(_cap.PNG_SIG)
    assert data['width'] == 4 and data['height'] == 2 and data['backend'] == 'fake'


def test_describe_ok_and_empty_prompt_400(client):
    r = client.post('/api/screen/describe', json={'prompt': 'найди все кнопки'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['text'] == 'окно с кнопкой'
    assert data['elements'][0]['label'] == 'ОК' and data['elements'][0]['bbox'] == [0.1, 0.2, 0.3, 0.4]
    assert data['model'] == 'qwen2-vl-2b-instruct' and data['vram_mb'] == 4096
    assert data['shot'] and data['shot']['width'] == 4
    r2 = client.post('/api/screen/describe', json={'prompt': '  '}, headers=GOOD_ORIGIN)
    assert r2.status_code == 400 and r2.json()['code'] == 'empty_prompt'


def test_describe_with_png_b64_and_invalid_base64(client):
    r = client.post('/api/screen/describe',
                    json={'prompt': 'p', 'png_b64': base64.b64encode(PNG).decode('ascii')},
                    headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    assert r.json()['shot'] is None
    r2 = client.post('/api/screen/describe', json={'prompt': 'p', 'png_b64': '!!!'}, headers=GOOD_ORIGIN)
    assert r2.status_code == 400 and r2.json()['code'] == 'invalid_base64'


def test_ocr_ok(client):
    r = client.post('/api/screen/ocr', json={'langs': 'rus+eng'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['engine'] == 'tesseract'
    assert data['text'] == 'Привет мир' and len(data['boxes']) == 1
    m = client.get('/api/screen/metrics').json()
    assert any(e.get('kind') == 'api.screen.ocr' for e in m['events'])


def test_security_audit_lists_screen_mutating_routes(client):
    r = client.get('/api/security/audit')
    assert r.status_code == 200
    paths = {e['path'] for e in r.json()['mutating_api']}
    for p in ('/api/screen/capture', '/api/screen/describe', '/api/screen/ocr'):
        assert p in paths, p
