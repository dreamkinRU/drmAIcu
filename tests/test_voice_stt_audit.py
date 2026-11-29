# -*- coding: utf-8 -*-
"""Lane16 VOICE (issue #136, §8.4, R-080): unit + e2e-тесты core/voice/stt_audit.py и GET/POST /api/voice/audit[*].

Матрица «модель → поддержка» (ru/WER-оценка/VRAM/latency), бенчмарк на инъектированном transcribe_fn
(детерминированные ответы, WER через asr.wer), рекомендации по VRAM, сохранение отчёта
data/voice/stt_audit.json (во временный base_dir). REST: read-only /api/voice/audit, mutating
/api/voice/audit/run под origin-guard (403 без Origin, 200 с loopback-Origin); сэмплы бенчмарка
идут только через локальный ASR (local_only=True). Без скачивания моделей.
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
from core.voice import asr as _asr  # noqa: E402
from core.voice import channel as _channel  # noqa: E402
from core.voice import stt_audit as _audit  # noqa: E402
from core.voice import store as _vstore  # noqa: E402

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
    app = FastAPI(title='drmAIcu voice lane16 e2e')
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
    monkeypatch.setattr(_vstore, 'VOICE_DIR', str(tmp_path))
    yield tmp_path


def _fake_transcribe(fail_tiers=()):
    texts = {'small': 'привет мои дела', 'medium': 'привет как дела', 'large': 'привет как дела'}

    def fn(tier, audio, language):
        if tier in fail_tiers:
            raise RuntimeError('backend %s unavailable' % tier)
        return {'success': True, 'text': texts[tier], 'tier': tier, 'model': _asr.TIERS[tier]['model'],
                'backend': 'local', 'confidence': 0.9, 'elapsed_ms': 5.0, 'retries': 0}
    return fn


def _samples(n=3, reference='привет как дела'):
    wav = _channel.pcm16_to_wav(b'\x01\x00' * 16000, 16000)  # 1 с «тишины» как валидный wav
    return [{'audio': wav, 'reference': reference, 'duration_sec': 1.0} for _ in range(n)]


def test_matrix_structure_and_ru_support():
    rows = _audit.build_matrix()
    assert [r['tier'] for r in rows] == list(_asr.TIER_ORDER)
    for r in rows:
        assert r['ru'].startswith('full')
        assert r['vram_gb'] and r['disk_gb'] and r['params_m']
        assert r['wer_ru_est'] is not None and r['latency_class'] and r['role']
        assert isinstance(r['installed'], bool) and isinstance(r['bytes'], int)
    vram = [r['vram_gb'] for r in rows]
    wer = [r['wer_ru_est'] for r in rows]
    assert vram == sorted(vram) and wer == sorted(wer, reverse=True)  # small→large: VRAM растёт, WER падает


def test_targets_and_default_config():
    tgt = _audit.targets()
    assert tgt['wer_target'] == 0.12 and tgt['p95_ms_target'] == 1500 and tgt['report_file'] == 'stt_audit.json'
    cfg = _vstore.load_config()
    assert cfg['tts']['enabled'] is True
    assert cfg['asr']['audit']['wer_target'] == 0.12
    patch = _audit.default_config_patch()
    assert patch['asr']['preferred_tier'] == 'medium' and patch['asr']['audit']['report_file'] == 'stt_audit.json'


def test_benchmark_tier_stats_and_wer():
    stats = _audit.benchmark_tier('medium', _samples(3), _fake_transcribe(), language='ru')
    assert stats['samples'] == 3 and stats['ok'] == 3
    assert stats['ms_p50'] is not None and stats['ms_p95'] is not None
    assert stats['wer_mean'] == 0.0  # reference совпадает с текстом fake medium
    assert stats['rtf_mean'] is not None and stats['errors'] == []
    bad = _audit.benchmark_tier('small', _samples(2), _fake_transcribe(fail_tiers=('small',)))
    assert bad['ok'] == 0 and bad['samples'] == 0 and bad['errors']


def test_benchmark_all_tiers():
    out = _audit.run_benchmarks(_samples(2), transcribe_fn=_fake_transcribe())
    assert set(out['tiers'].keys()) == set(_asr.TIER_ORDER)
    assert out['tiers']['large']['wer_mean'] == 0.0


def test_recommendations_vram_aware():
    low = _audit.recommendations(resources_fn=lambda: {'vram': {'supported': True, 'total_gb': 4.0, 'used_gb': 3.6}})
    assert low['preferred_tier'] == 'small'  # usage 0.9 >= 0.85 → eviction в small
    assert low['long_audio_tier'] == 'large'
    assert any('preferred_tier=' in n for n in low['notes'])
    high = _audit.recommendations(resources_fn=lambda: {'vram': {'supported': True, 'total_gb': 12.0, 'used_gb': 0.0}})
    assert high['preferred_tier'] == 'large'  # влезает самый большой tier
    benchs = {'tiers': {'medium': {'wer_mean': 0.3, 'ms_p95': 5000.0}}}
    rec = _audit.recommendations(resources_fn=lambda: {'vram': {'supported': False}}, benchmarks=benchs)
    assert any('WER' in n for n in rec['notes']) and any('p95' in n for n in rec['notes'])


def test_run_audit_persists_report_and_journal(tmp_path):
    report = _audit.run_audit(samples=_samples(2), benchmark=True, transcribe_fn=_fake_transcribe(), base_dir=str(tmp_path))
    assert report['schema_version'] == 1 and report['language'] == 'ru'
    assert set(report['benchmarks']['tiers'].keys()) == set(_asr.TIER_ORDER)
    assert report['recommendations']['preferred_tier'] in _asr.TIERS
    stored = _audit.load_report(str(tmp_path))
    assert stored and stored['generated_at'] == report['generated_at']
    raw = _vstore.load_runtime_json('stt_audit.json', None, base_dir=str(tmp_path))
    assert raw['benchmarks']['tiers']['medium']['wer_mean'] == 0.0
    journal = _vstore.journal_read(base_dir=str(tmp_path))
    assert any(j.get('kind') == 'audit' for j in journal)
    counters = _obs.snapshot_metrics()['counters']
    assert counters.get('voice.audit.runs:benchmark=1') == 1
    # read-only audit подхватывает benchmarks из сохранённого отчёта
    rep = _audit.audit(base_dir=str(tmp_path))
    assert rep['benchmarks'] is not None and rep['last_report_at'] == report['generated_at']
    assert len(rep['matrix']) == 3


class FakeManager:
    def __init__(self):
        self.calls = []

    def transcribe(self, audio_bytes, language='ru', tier=None, duration_sec=None, consent=None, local_only=False):
        self.calls.append({'tier': tier, 'local_only': local_only, 'language': language})
        return {'success': True, 'text': 'привет как дела', 'tier': tier or 'medium', 'backend': 'local',
                'model': 'fake', 'confidence': 0.95, 'elapsed_ms': 3.0, 'retries': 0}


def test_api_audit_read_only(client):
    r = client.get('/api/voice/audit')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert [row['tier'] for row in data['audit']['matrix']] == ['small', 'medium', 'large']
    assert data['audit']['targets']['wer_target'] == 0.12
    assert 'runtime' in data['audit'] and 'recommendations' in data['audit']


def test_api_audit_run_guard_and_benchmark(client, monkeypatch):
    fake = FakeManager()
    monkeypatch.setattr(_asr, 'get_manager', lambda: fake)
    r = client.post('/api/voice/audit/run', json={'benchmark': True, 'samples': []})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    wav = _channel.pcm16_to_wav(b'\x02\x00' * 8000, 16000)
    payload = {'benchmark': True, 'language': 'ru',
               'samples': [{'audio_b64': base64.b64encode(wav).decode('ascii'),
                            'reference': 'привет как дела', 'duration_sec': 0.5}]}
    r2 = client.post('/api/voice/audit/run', json=payload, headers=GOOD_ORIGIN)
    assert r2.status_code == 200
    data = r2.json()
    assert data['success'] is True
    assert set(data['report']['benchmarks']['tiers'].keys()) == set(_asr.TIER_ORDER)
    assert all(c['local_only'] is True for c in fake.calls), 'сэмплы аудита — только локально (local_only)'
    r3 = client.get('/api/voice/audit').json()
    assert r3['last_report'] is not None and r3['last_report']['benchmarks'] is not None


def test_api_audit_run_invalid_sample_400(client, monkeypatch):
    monkeypatch.setattr(_asr, 'get_manager', lambda: FakeManager())
    r = client.post('/api/voice/audit/run', json={'benchmark': True, 'samples': [{'audio_b64': '!!!'}]}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'invalid_base64'


def test_security_audit_lists_lane16_mutating_routes(client):
    r = client.get('/api/security/audit')
    paths = {e['path'] for e in r.json()['mutating_api']}
    for p in ('/api/voice/audit/run', '/api/voice/channel/push', '/api/voice/channel/reset', '/api/voice/tts/config'):
        assert p in paths, p
