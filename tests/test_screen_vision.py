# -*- coding: utf-8 -*-
"""Lane4 SCREEN-CAP (issue #106, R-046): юнит-тесты core/screen/vision.py — моки http_post/http_get, без моделей.

VRAM-aware pick_tier (usage >= 0.85 -> small), контракт describe() {"text","elements","model","vram_mb"},
ленивый parse_elements, eviction/unload (keep_alive=0), метрики screen.vision.*, VisionUnavailable.
"""
import base64
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import core.screen as _screen  # noqa: E402
from core import obs as _obs  # noqa: E402
from core.screen import capture as _cap  # noqa: E402
from core.screen import vision as _vision  # noqa: E402


def _png(w=4, h=2):
    rgb = bytes(range(w * h * 3))
    return _cap.encode_png_rgb(rgb, w, h)


def _res(used_gb, total_gb=24.0):
    return {'ram': {'supported': True, 'used_gb': 8.0, 'total_gb': 32.0},
            'vram': {'supported': True, 'used_gb': used_gb, 'total_gb': total_gb, 'gpus': 1},
            'platform': 'linux', 'sampled_at': 't'}


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    _obs.reset()
    monkeypatch.setattr(_screen, 'SCREEN_DIR', str(tmp_path))
    yield tmp_path


def test_parse_elements_json_block():
    text = 'Вот ответ: {"summary": "окно входа", "elements": [{"label": "Войти", "role": "button", "bbox": [0.1, 0.9, 0.3, 0.95]}, {"label": "x", "role": "input", "bbox": "bad"}]} лишний текст'
    summary, elements = _vision.parse_elements(text)
    assert summary == 'окно входа'
    assert elements[0]['label'] == 'Войти' and elements[0]['bbox'] == [0.1, 0.9, 0.3, 0.95]
    assert elements[1]['bbox'] is None


def test_parse_elements_fallback_empty():
    summary, elements = _vision.parse_elements('просто текст без json')
    assert summary == 'просто текст без json' and elements == []


def test_pick_tier_vram_aware():
    cfg = _screen.DEFAULT_CONFIG
    assert _vision.pick_tier(resources=_res(21.0), cfg=cfg) == 'small'
    assert _vision.pick_tier(resources=_res(8.0), cfg=cfg) == 'large'
    assert _vision.pick_tier(resources=_res(8.0), preferred='large', cfg=cfg) == 'large'
    assert _vision.pick_tier(resources=_res(20.0), preferred='large', cfg=cfg) == 'small'
    unsup = {'vram': {'supported': False, 'used_gb': None, 'total_gb': None}}
    assert _vision.pick_tier(resources=unsup, cfg=cfg) == 'small'


def test_vram_used_mb_unsupported_is_minus_one():
    assert _vision.vram_used_mb({'vram': {'supported': False, 'used_gb': None, 'total_gb': None}}) == -1
    assert _vision.vram_used_mb(_res(9.0)) == 9216


class _FakeHttp:
    def __init__(self, models, content):
        self.models = models
        self.content = content
        self.posts = []

    def get(self, url, timeout):
        return {'models': [{'name': m} for m in self.models]}

    def post(self, url, payload, timeout):
        self.posts.append((url, payload))
        if url.endswith('/api/chat'):
            return {'message': {'content': self.content}}
        return {'done': True}


def test_describe_contract_and_unload(tmp_path):
    content = '{"summary": "IDE с файлом", "elements": [{"label": "Run", "role": "button", "bbox": [0.5, 0.02, 0.6, 0.06]}]}'
    http = _FakeHttp(['qwen2-vl-2b-instruct'], content)
    mgr = _vision.VisionManager(base_dir=str(tmp_path),
                                resources_fn=lambda: {'vram': {'supported': False, 'used_gb': None, 'total_gb': None}},
                                http_post=http.post, http_get=http.get)
    res = mgr.describe(_png(), 'опиши экран')
    assert set(('text', 'elements', 'model', 'vram_mb')) <= set(res)
    assert res['text'] == 'IDE с файлом'
    assert res['elements'][0]['label'] == 'Run' and res['elements'][0]['bbox'] == [0.5, 0.02, 0.6, 0.06]
    assert res['model'] == 'qwen2-vl-2b-instruct' and res['tier'] == 'small'
    assert res['vram_mb'] == -1
    chat_calls = [p for u, p in http.posts if u.endswith('/api/chat')]
    assert chat_calls and chat_calls[0]['model'] == 'qwen2-vl-2b-instruct'
    assert chat_calls[0]['messages'][0]['images'] == [base64.b64encode(_png()).decode('ascii')]
    assert any(p.get('keep_alive') == 0 for u, p in http.posts if u.endswith('/api/generate'))
    snap = _obs.snapshot_metrics()
    assert snap['counters'].get('screen.vision.runs:model=qwen2-vl-2b-instruct,tier=small') == 1
    assert 'screen.vision.last_ms' in snap['gauges']
    journal = _screen.journal_read(base_dir=str(tmp_path))
    assert any(j.get('kind') == 'vision' and j.get('model') == 'qwen2-vl-2b-instruct' for j in journal)


def test_describe_model_not_installed_raises(tmp_path):
    http = _FakeHttp(['llama3'], '{}')
    mgr = _vision.VisionManager(base_dir=str(tmp_path),
                                resources_fn=lambda: {'vram': {'supported': False}},
                                http_post=http.post, http_get=http.get)
    with pytest.raises(_vision.VisionUnavailable) as ei:
        mgr.describe(_png(), 'промпт', model='qwen2-vl-7b-instruct')
    assert 'не установлена' in str(ei.value)


def test_describe_evicts_at_high_vram(tmp_path):
    http = _FakeHttp(['qwen2-vl-7b-instruct', 'qwen2-vl-2b-instruct'], '{"summary": "s", "elements": []}')
    mgr = _vision.VisionManager(base_dir=str(tmp_path),
                                resources_fn=lambda: _res(21.0),
                                http_post=http.post, http_get=http.get)
    mgr._loaded['qwen2-vl-7b-instruct'] = 1.0
    res = mgr.describe(_png(), 'p', model='qwen2-vl-2b-instruct')
    assert res['tier'] == 'small'
    assert 'qwen2-vl-7b-instruct' not in mgr._loaded
    assert any(p.get('keep_alive') == 0 and p.get('model') == 'qwen2-vl-7b-instruct'
               for u, p in http.posts if u.endswith('/api/generate'))
    assert _obs.snapshot_metrics()['gauges'].get('screen.vram.utilization') == round(21.0 / 24.0, 4)


def test_describe_rejects_bad_input(tmp_path):
    mgr = _vision.VisionManager(base_dir=str(tmp_path), resources_fn=lambda: {'vram': {'supported': False}},
                                http_post=lambda *a, **k: {}, http_get=lambda *a, **k: {'models': []})
    with pytest.raises(_vision.VisionUnavailable):
        mgr.describe(b'not-png', 'p')
    with pytest.raises(_vision.VisionUnavailable):
        mgr.describe(_png(), '   ')
