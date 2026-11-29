# -*- coding: utf-8 -*-
"""lane28 MODEL-MGMT (issue #158): R-098 VRAM offload-advisor — unit-тесты core/models/vram_advisor.py + e2e REST /api/models/advisor/*.

- эвристика: quant_bpp, _parse_params_b, estimate_arch (7B → ~32-35 слоёв, hidden 4096);
- advise: full / partial / cpu / unknown; claims уменьшают budget; reserve;
- OBS-01 «unsupported ≠ 0»: vram_supported=False → n_gpu_layers=-1, mode='unknown' (fail-open, НЕ 0);
- recommend(): модель из registry (size_gb/quant) + замер VRAM (инъекция sample_vram) + claims;
- OBS-01 метрики: models.advisor.recommend / recommendations / gauge n_gpu_layers.last;
- e2e: GET /api/models/advisor 200 read-only; POST /api/models/advisor/recommend без Origin → 403, с Origin → 200.

Запуск: python -m pytest tests/test_vram_advisor.py -q
"""
import json
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import core.obs as obs  # noqa: E402
import core.router as R  # noqa: E402
from core import model_registry as mr  # noqa: E402
from core.models import vram_advisor as va  # noqa: E402


@pytest.fixture()
def env(tmp_path):
    obs.reset()
    R.configure(str(tmp_path))
    mr.configure(str(tmp_path))
    yield tmp_path
    mr.reset()
    R.reset()
    obs.reset()


# ---------------------------------------------------------------- heuristics

def test_quant_bpp_and_params_parsing():
    assert va.quant_bpp('Q4_K_M') == va.QUANT_BPP['q4_k_m']
    assert va.quant_bpp('q8_0') == 1.05
    assert va.quant_bpp('fp16') == 2.0 and va.quant_bpp('bf16') == 2.0 and va.quant_bpp('fp32') == 4.0
    assert va.quant_bpp('') is None and va.quant_bpp(None) is None
    assert va.quant_bpp('q6_k') == 0.80
    assert va._parse_params_b('7b') == 7.0 and va._parse_params_b('0.5B') == 0.5
    assert va._parse_params_b('junk') is None


def test_estimate_arch_sane_for_7b_70b():
    layers, hidden = va.estimate_arch(7)
    assert hidden == 4096 and 28 <= layers <= 40, (layers, hidden)
    layers70, hidden70 = va.estimate_arch(70)
    assert layers70 > layers and hidden70 > hidden
    assert va.estimate_arch(0) == (None, None)


# ---------------------------------------------------------------- advise

def test_advise_full_gpu():
    r = va.advise(params_b=7, quant='Q4_K_M', context_tokens=4096, vram_free_gb=100.0, vram_total_gb=100.0, vram_supported=True)
    assert r['mode'] == 'full' and r['fits'] is True
    assert r['n_gpu_layers'] == r['max_layers'] and r['launch'] == {'n_gpu_layers': r['n_gpu_layers'], 'n_ctx': 4096}
    assert r['est_vram_gb'] > 0 and r['model']['weights_gb'] == pytest.approx(7 * 0.55 / 1.073741824, abs=0.1)


def test_advise_partial_and_claims_budget():
    r = va.advise(params_b=70, quant='Q4_K_M', context_tokens=8192, vram_free_gb=24.0, vram_total_gb=24.0, vram_supported=True, claims_gb=2.0, reserve_gb=1.0)
    assert r['mode'] == 'partial' and 0 < r['n_gpu_layers'] < r['max_layers']
    assert r['budget_gb'] == pytest.approx(24.0 - 1.0 - 2.0, abs=0.01)
    r_cpu = va.advise(params_b=7, quant='Q4_K_M', context_tokens=8192, vram_free_gb=0.5, vram_total_gb=8.0, vram_supported=True)
    assert r_cpu['mode'] == 'cpu' and r_cpu['n_gpu_layers'] == 0 and r_cpu['fits'] is False


def test_advise_unsupported_is_fail_open_not_zero():
    """OBS-01: без nvidia-smi vram=null → n_gpu_layers=-1 (все слои), а не 0."""
    r = va.advise(size_gb=4.7, quant='Q4_K_M', vram_supported=False, vram_free_gb=None, vram_total_gb=None)
    assert r['mode'] == 'unknown' and r['n_gpu_layers'] == -1 and r['fits'] is None
    assert r['launch'] == {'n_gpu_layers': -1, 'n_ctx': r['model']['context_tokens']}
    assert 'unsupported' in r['reason']
    # size_gb → params_b оценка
    assert r['model']['params_b'] == pytest.approx(4.7 * 1.073741824 / 0.55, abs=0.2)


def test_advise_size_gb_only_and_unknown_model():
    r = va.advise(size_gb=4.7, quant='q4_k_m', context_tokens=8192, vram_free_gb=8.0, vram_total_gb=8.0, vram_supported=True)
    assert r['n_gpu_layers'] is not None and r['max_layers'] and r['max_layers'] >= 8
    r2 = va.advise(vram_free_gb=8.0, vram_supported=True)
    assert r2['mode'] == 'unknown' and r2['n_gpu_layers'] == -1  # нет данных о модели → fail-open


def test_recommend_from_registry_and_metrics(env, monkeypatch):
    mr.get_registry().upsert('llamacpp', 'Org/M/model-q4_k_m.gguf', size_gb=4.7, quant='Q4_K_M', source='manager', kind='local')
    monkeypatch.setattr(va, 'sample_vram', lambda: {'supported': True, 'used_gb': 2.0, 'total_gb': 100.0, 'free_gb': 98.0, 'gpus': 1})
    monkeypatch.setattr(va, 'claims_occupied_gb', lambda: 0.0)
    r = va.recommend(provider='llamacpp', model='Org/M/model-q4_k_m.gguf', context_tokens=4096)
    assert r['mode'] == 'full' and r['n_gpu_layers'] == r['max_layers']
    assert r['source']['from_registry'] is True and r['model']['size_gb'] == 4.7 and r['model']['quant'] == 'q4_k_m'
    snap = obs.snapshot_metrics()
    assert any(k.startswith('models.advisor.recommendations') for k in snap.get('counters', {}))
    assert 'models.advisor.n_gpu_layers.last' in snap.get('gauges', {})
    assert any(e['kind'] == 'models.advisor.recommend' for e in obs.query(limit=100))
    # ad-hoc параметры
    r2 = va.recommend(params_b='7b', quant='Q8_0', context_tokens=8192)
    assert r2['model']['params_b'] == 7.0 and r2['source']['from_registry'] is False


# ---------------------------------------------------------------- e2e REST

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def test_advisor_api_e2e(env, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api import ALL_ROUTERS
    from api.shared import local_origin_guard
    from core.plugins.routes import plugin_router

    monkeypatch.setattr(va, 'sample_vram', lambda: {'supported': True, 'used_gb': 4.0, 'total_gb': 24.0, 'free_gb': 20.0, 'gpus': 1})
    monkeypatch.setattr(va, 'claims_occupied_gb', lambda: 1.5)

    app = FastAPI(title='drmAIcu lane28 advisor e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    c = TestClient(_LoopbackClient(app), base_url='http://localhost:8080')

    r = c.get('/api/models/advisor')
    assert r.status_code == 200 and r.json()['success']
    assert r.json()['vram']['supported'] is True and r.json()['vram']['free_gb'] == 20.0
    assert r.json()['claims_gb'] == 1.5

    # POST без Origin → 403 origin_required
    r = c.post('/api/models/advisor/recommend', json={'params_b': '7b', 'quant': 'Q4_K_M'})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'

    # с Origin → рекомендация
    r = c.post('/api/models/advisor/recommend', json={'params_b': '7b', 'quant': 'Q4_K_M', 'context_tokens': 4096}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True, r.text
    rec = r.json()['recommendation']
    assert rec['n_gpu_layers'] is not None and rec['mode'] in ('full', 'partial', 'cpu')
    assert rec['budget_gb'] == pytest.approx(20.0 - 1.0 - 1.5, abs=0.01)
    assert rec['launch']['n_ctx'] == 4096

    # unsupported → fail-open -1 (через GET overview с реальным замером без GPU в CI)
    monkeypatch.setattr(va, 'sample_vram', lambda: {'supported': False, 'used_gb': None, 'total_gb': None, 'free_gb': None, 'gpus': 0})
    r = c.post('/api/models/advisor/recommend', json={'size_gb': 4.7, 'quant': 'Q4_K_M'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['recommendation']['n_gpu_layers'] == -1
    assert r.json()['recommendation']['mode'] == 'unknown'
