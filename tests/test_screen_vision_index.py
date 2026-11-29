# -*- coding: utf-8 -*-
"""Lane18 SCREEN-UIA (issue #138, R-086 / SCR-02): тесты vision-контура + индексации экрана — core/screen/index.py + REST api/routes_screen.py.

Vision — моки (capture_fn/vision_fn), без скачивания моделей: refresh → data/screen/index/{latest.json,entries/} (tmp_path),
query по индексу, retention, VRAM-aware снапшоты (vram_usage + read-only router matrix), redaction.
e2e REST (slim-окружение, как tests/test_screen_api.py): GET /api/screen/index/{status,latest,query},
POST /api/screen/index/refresh — без Origin → 403, с loopback-Origin → 200, vision недоступна → 503.
"""
import json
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
from core.screen import index as _index  # noqa: E402
from core.screen import vision as _vision  # noqa: E402
from api import routes_screen as _rs  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

W, H = 100, 50
PNG = _cap.encode_png_rgb(bytes((i * 7) % 256 for i in range(W * H * 3)), W, H)

CONTOUR = {
    'summary': 'Открыто окно Блокнота с заметкой',
    'active_window': 'Блокнот — заметки.txt',
    'elements': [
        {'label': 'Сохранить', 'role': 'button', 'bbox': [0.1, 0.2, 0.3, 0.4], 'text': 'Сохранить', 'state': 'active'},
        {'label': 'Текст документа', 'role': 'input', 'bbox': [0.0, 0.4, 1.0, 1.0], 'text': 'привет мир', 'state': 'readonly'},
    ],
    'notable_states': ['фокус в редакторе'],
}

RES_HIGH_VRAM = {'ram': {'supported': True, 'used_gb': 4.0, 'total_gb': 16.0},
                 'vram': {'supported': True, 'used_gb': 7.2, 'total_gb': 8.0, 'gpus': 1}}
RES_LOW_VRAM = {'ram': {'supported': True, 'used_gb': 4.0, 'total_gb': 16.0},
                'vram': {'supported': True, 'used_gb': 1.0, 'total_gb': 16.0, 'gpus': 1}}


def fake_capture(monitor=0):
    return {'png': PNG, 'width': W, 'height': H, 'at': '2026-11-29T12:00:00.000Z',
            'monitor': int(monitor or 0), 'backend': 'fake', 'bytes': len(PNG),
            'cache_path': 'shots/shot_fake.png'}


def fake_vision(image_png, prompt, model=None):
    assert image_png.startswith(b'\x89PNG')
    assert 'vision-контур' in prompt
    return {'text': json.dumps(CONTOUR, ensure_ascii=False),
            'elements': CONTOUR['elements'], 'model': model or 'qwen2-vl-2b-instruct',
            'vram_mb': 4096, 'tier': 'small', 'elapsed_ms': 42.0, 'raw': ''}


def make_indexer(tmp_path, resources=None):
    return _index.ScreenIndexer(base_dir=str(tmp_path), resources_fn=lambda: (resources or RES_LOW_VRAM))


# ---------------------------------------------------------------------------
# unit: parse_contour / bbox / vram-aware / refresh+store+query
# ---------------------------------------------------------------------------

def test_parse_contour_variants():
    c = _index.parse_contour(json.dumps(CONTOUR, ensure_ascii=False))
    assert c['summary'].startswith('Открыто окно') and len(c['elements']) == 2
    assert c['elements'][0]['bbox'] == [0.1, 0.2, 0.3, 0.4] and c['elements'][0]['text'] == 'Сохранить'
    fenced = _index.parse_contour('```json\n' + json.dumps(CONTOUR, ensure_ascii=False) + '\n```')
    assert len(fenced['elements']) == 2
    noise = _index.parse_contour('просто текст без JSON')
    assert noise['elements'] == [] and noise['summary'] == 'просто текст без JSON'
    bad = _index.parse_contour('{"elements": [{"label": "x", "bbox": [0, 0, 2, 9]}]}')  # bbox клампится 0..1
    assert bad['elements'][0]['bbox'] == [0.0, 0.0, 1.0, 1.0]
    empty = _index.parse_contour('')
    assert empty['elements'] == []


def test_bbox_abs():
    assert _index._bbox_abs([0.1, 0.2, 0.3, 0.4], W, H) == [10, 10, 30, 20]
    assert _index._bbox_abs(None, W, H) is None
    assert _index._bbox_abs([0, 0, 1, 1], 0, 0) is None


def test_vram_aware_pick_tier():
    cfg = _screen.load_config(str('/tmp/idx-cfg-test'))
    assert _vision.pick_tier(resources=RES_HIGH_VRAM, cfg=cfg) == 'small'  # usage 0.9 ≥ 0.85
    assert _vision.pick_tier(resources=RES_LOW_VRAM, cfg=cfg) == 'large'   # free 15 GB ≥ 9


def test_router_snapshot_read_only_no_writes():
    from core.router.matrix import default_data_dir
    matrix_path = os.path.join(default_data_dir(), 'matrix.json')
    existed = os.path.exists(matrix_path)
    snap = _index._router_snapshot()
    assert snap.get('source') == 'data/router/matrix.json'
    assert 'models' in snap
    assert os.path.exists(matrix_path) == existed  # read-only: файл не создаётся/не меняется


def test_refresh_stores_document_and_query(tmp_path):
    _obs.reset()
    idx = make_indexer(tmp_path, resources=RES_HIGH_VRAM)
    r = idx.refresh(capture_fn=fake_capture, vision_fn=fake_vision)
    assert r['success'] is True
    doc = r['document']
    assert doc['kind'] == 'screen-index' and doc['model'] == 'qwen2-vl-2b-instruct'
    assert doc['vram_usage'] == pytest.approx(0.9)  # VRAM-aware снапшот в документе
    assert doc['router'].get('source') == 'data/router/matrix.json'
    assert doc['elements'][0]['bbox_abs'] == [10, 10, 30, 20]
    assert doc['shot']['width'] == W and doc['shot']['backend'] == 'fake'
    # хранение: latest.json + entries/
    assert os.path.isfile(os.path.join(str(tmp_path), 'index', 'latest.json'))
    assert os.path.isdir(os.path.join(str(tmp_path), 'index', 'entries'))
    assert idx.latest()['at'] == doc['at']
    assert len(idx.entries(limit=10)) == 1
    # journal + obs
    rows = _screen.journal_read(limit=10, base_dir=str(tmp_path))
    assert rows[-1]['kind'] == 'index' and rows[-1]['elements'] == 2
    snap = _obs.snapshot_metrics()
    assert any(k.startswith('screen.index.refresh:') and 'result=ok' in k for k in snap['counters'])
    assert 'screen.index.elements.last' in snap['gauges']
    # query по индексу
    q = idx.query('Сохранить')
    assert q['matches'] and q['matches'][0]['label'] == 'Сохранить' and q['matches'][0]['score'] == 1.0
    assert q['matches'][0]['bbox_abs'] == [10, 10, 30, 20]
    q2 = idx.query('блокнота')  # summary-совпадение
    assert any(m['kind'] == 'summary' for m in q2['matches'])
    assert idx.query('zzz-nothing')['matches'] == []
    assert idx.query('')['matches'] == [] and idx.query('')['scanned_docs'] == 0


def test_refresh_retention_prune(tmp_path):
    _screen.save_config({'index': {'max_entries': 2}}, base_dir=str(tmp_path))
    idx = make_indexer(tmp_path)
    for _ in range(3):
        r = idx.refresh(capture_fn=fake_capture, vision_fn=fake_vision)
        assert r['success'] is True
    assert len(idx.entries(limit=50)) == 2


def test_refresh_vision_unavailable(tmp_path):
    idx = make_indexer(tmp_path)

    def boom(image_png, prompt, model=None):
        raise _vision.VisionUnavailable('нет модели')
    r = idx.refresh(capture_fn=fake_capture, vision_fn=boom)
    assert r['success'] is False and r['code'] == 'vision_unavailable'
    assert idx.latest() is None


def test_refresh_capture_fails(tmp_path):
    idx = make_indexer(tmp_path)

    def bad_cap(monitor=0):
        raise _cap.CaptureUnavailable('headless')
    r = idx.refresh(capture_fn=bad_cap, vision_fn=fake_vision)
    assert r['success'] is False and r['code'] == 'capture_unavailable'


def test_status_empty_and_after_refresh(tmp_path):
    idx = make_indexer(tmp_path)
    st = idx.status()
    assert st['available'] is False and st['entries'] == 0 and st['index_dir'] == 'index'
    assert 'vram_usage_now' in st and 'limits' in st
    idx.refresh(capture_fn=fake_capture, vision_fn=fake_vision)
    st = idx.status()
    assert st['available'] is True and st['entries'] == 1
    assert st['latest']['elements'] == 2 and st['latest']['model'] == 'qwen2-vl-2b-instruct'
    assert st['dir_bytes'] > 0


# ---------------------------------------------------------------------------
# e2e REST (slim-app, как test_screen_api)
# ---------------------------------------------------------------------------

class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu screen index e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    _obs.reset()
    _index.reset_indexer()
    monkeypatch.setattr(_screen, 'SCREEN_DIR', str(tmp_path))
    monkeypatch.setattr(_index, '_default_capture', lambda: fake_capture)
    monkeypatch.setattr(_index, '_default_vision', lambda: fake_vision)
    yield tmp_path


def test_index_routes_registered():
    paths = {r.path for r in _rs.router.routes}
    for p in ('/api/screen/index/status', '/api/screen/index/latest',
              '/api/screen/index/query', '/api/screen/index/refresh'):
        assert p in paths, p


def test_index_read_only_endpoints_empty(client):
    s = client.get('/api/screen/index/status')
    assert s.status_code == 200 and s.json()['success'] is True and s.json()['index']['available'] is False
    r = client.get('/api/screen/index/latest')
    assert r.status_code == 404 and r.json()['code'] == 'index_empty'
    q0 = client.get('/api/screen/index/query')
    assert q0.status_code == 400 and q0.json()['code'] == 'empty_query'
    q = client.get('/api/screen/index/query?q=что-то')
    assert q.status_code == 200 and q.json()['matches'] == [] and q.json()['scanned_docs'] == 0


def test_index_refresh_requires_origin(client):
    r = client.post('/api/screen/index/refresh', json={})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'


def test_index_refresh_then_latest_and_query(client, _isolate):
    tmp_path = _isolate
    r = client.post('/api/screen/index/refresh', json={'monitor': 0}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    doc = r.json()['document']
    assert doc['elements'][0]['label'] == 'Сохранить' and doc['elements'][0]['bbox_abs'] == [10, 10, 30, 20]
    assert os.path.isfile(os.path.join(str(tmp_path), 'index', 'latest.json'))
    latest = client.get('/api/screen/index/latest')
    assert latest.status_code == 200 and latest.json()['document']['at'] == doc['at']
    q = client.get('/api/screen/index/query?q=Сохранить&limit=5')
    assert q.status_code == 200
    assert q.json()['matches'] and q.json()['matches'][0]['score'] == 1.0
    st = client.get('/api/screen/index/status').json()['index']
    assert st['available'] is True and st['entries'] == 1 and st['latest']['elements'] == 2


def test_index_refresh_vision_unavailable_503(client, monkeypatch):
    def boom():
        def _v(image_png, prompt, model=None):
            raise _vision.VisionUnavailable('нет модели')
        return _v
    monkeypatch.setattr(_index, '_default_vision', boom)
    r = client.post('/api/screen/index/refresh', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 503 and r.json()['code'] == 'vision_unavailable'
