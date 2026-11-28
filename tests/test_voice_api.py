# -*- coding: utf-8 -*-
"""Lane3 VOICE (issue #102, R-033..R-037): e2e REST-тесты api/routes_voice.py (slim-окружение, без nicegui).

Тот же wiring, что в main.py: FastAPI() + local_origin_guard + plugin_router + ALL_ROUTERS
(теперь с voice_router). TestClient (httpx) + loopback-shim клиента. ASR/TTS/loop — фейки через
monkeypatch get_manager/get_engine/get_loop; store.VOICE_DIR -> tmp_path. Без скачивания моделей.
Сценарии: read-only status/models/metrics/journal; mutating POST без Origin -> 403 origin_required;
с валидным loopback-Origin -> 200; transcribe/synthesize/turn/cloud-consent; security/audit видит
mutating voice-маршруты.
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
from core.voice import loop as _loop  # noqa: E402
from core.voice import store as _vstore  # noqa: E402
from core.voice import tts as _tts  # noqa: E402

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
    app = FastAPI(title='drmAIcu voice e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


class FakeASRManager:
    def transcribe(self, audio_bytes, language='ru', tier=None, duration_sec=None, consent=None):
        return {'success': True, 'text': 'распознанный текст', 'language': language, 'tier': tier or 'medium',
                'model': 'fake', 'backend': 'local', 'confidence': 0.9, 'elapsed_ms': 12.0, 'retries': 0}


class FakeTTSEngine:
    def synthesize(self, text, voice=None, speed=None):
        return {'success': True, 'audio_b64': base64.b64encode(b'RIFFfake').decode('ascii'),
                'format': 'wav', 'sample_rate': 22050, 'elapsed_ms': 9.0,
                'voice': voice or 'ru-RU-dmitri-medium', 'speed': 1.0, 'chars': len(text)}


class FakeLoop:
    def run_turn(self, text, confirmation_token=None, synthesize=None):
        return {'success': True, 'correlation_id': 'voice-test', 'transcript': text, 'intent': 'answer',
                'capability': None, 'action': None, 'confirmation_required': False,
                'answer': 'ок: ' + text[:20], 'audio_b64': None, 'e2e_ms': 15.0}


@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    _obs.reset()
    monkeypatch.setattr(_vstore, 'VOICE_DIR', str(tmp_path))
    monkeypatch.setattr(_asr, 'get_manager', lambda: FakeASRManager())
    monkeypatch.setattr(_tts, 'get_engine', lambda: FakeTTSEngine())
    monkeypatch.setattr(_loop, 'get_loop', lambda: FakeLoop())
    yield tmp_path


def test_voice_router_registered():
    from api.routes_voice import router
    paths = {r.path for r in router.routes}
    for p in ('/api/voice/status', '/api/voice/models', '/api/voice/metrics', '/api/voice/journal',
              '/api/voice/transcribe', '/api/voice/synthesize', '/api/voice/turn', '/api/voice/cloud-consent'):
        assert p in paths, p


def test_status_read_only(client):
    r = client.get('/api/voice/status')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert set(data['backends']) == {'asr_faster_whisper', 'tts_piper', 'tts_kokoro', 'wakeword_openwakeword'}
    assert data['consent']['enabled'] is False
    assert 'ram' in data['resources'] and 'vram' in data['resources']
    assert 'small' in data['tiers'] and 'large' in data['tiers']


def test_models_read_only(client):
    r = client.get('/api/voice/models')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['catalog'].get('asr', {}).get('tiers')
    kinds = {m['kind'] for m in data['models']}
    assert {'asr', 'tts'} <= kinds


def test_metrics_read_only_with_targets(client):
    r = client.get('/api/voice/metrics')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['targets']['voice_e2e_p50_ms_max'] == 1500
    assert data['targets']['tts_p95_ms_max'] == 800
    assert data['targets']['asr_wer_max'] == 0.12
    assert isinstance(data['counters'], dict) and isinstance(data['events'], list)


def test_journal_read_only(client):
    r = client.get('/api/voice/journal?limit=10')
    assert r.status_code == 200
    assert r.json()['success'] is True and isinstance(r.json()['journal'], list)


def test_mutating_voice_rejected_without_origin(client):
    for path, payload in (('/api/voice/turn', {'text': 'привет'}),
                          ('/api/voice/transcribe', {'audio_b64': 'UklGRg=='}),
                          ('/api/voice/synthesize', {'text': 'привет'}),
                          ('/api/voice/cloud-consent', {'enabled': True})):
        r = client.post(path, json=payload)
        assert r.status_code == 403, path
        assert r.json()['code'] == 'origin_required', path


def test_transcribe_ok_with_local_origin(client):
    r = client.post('/api/voice/transcribe',
                    json={'audio_b64': base64.b64encode(b'RIFF....').decode('ascii'), 'language': 'ru'},
                    headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['text'] == 'распознанный текст'
    assert data['backend'] == 'local' and data['correlation_id']


def test_transcribe_invalid_base64_400(client):
    r = client.post('/api/voice/transcribe', json={'audio_b64': '!!!not-base64!!!'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400
    assert r.json()['code'] == 'invalid_base64'


def test_synthesize_ok_and_validation(client):
    r = client.post('/api/voice/synthesize', json={'text': 'привет мир'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['format'] == 'wav'
    assert base64.b64decode(data['audio_b64'])[:4] == b'RIFF'
    r2 = client.post('/api/voice/synthesize', json={'text': '  '}, headers=GOOD_ORIGIN)
    assert r2.status_code == 400 and r2.json()['code'] == 'empty_text'


def test_turn_ok_and_records_metrics(client):
    r = client.post('/api/voice/turn', json={'text': 'привет, расскажи что-нибудь'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['answer'].startswith('ок:')
    assert data['e2e_ms'] == 15.0
    m = client.get('/api/voice/metrics').json()
    assert any(e.get('kind') == 'api.voice.turn' for e in m['events'])


def test_turn_empty_text_400(client):
    r = client.post('/api/voice/turn', json={'text': ''}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'empty_text'


def test_cloud_consent_opt_in_and_journal(client, tmp_path):
    r = client.post('/api/voice/cloud-consent', json={'enabled': True, 'note': 'разрешаю cloud ASR для теста'},
                    headers=GOOD_ORIGIN)
    assert r.status_code == 200
    assert r.json()['consent']['enabled'] is True
    status = client.get('/api/voice/status').json()
    assert status['consent']['enabled'] is True
    journal = client.get('/api/voice/journal').json()['journal']
    assert any(j.get('kind') == 'consent' and j.get('cloud_asr_enabled') is True for j in journal)
    m = client.get('/api/voice/metrics').json()
    assert m['counters'].get('voice.cloud_consent:enabled=on') == 1
    r2 = client.post('/api/voice/cloud-consent', json={'enabled': False}, headers=GOOD_ORIGIN)
    assert r2.json()['consent']['enabled'] is False


def test_security_audit_lists_voice_mutating_routes(client):
    r = client.get('/api/security/audit')
    assert r.status_code == 200
    paths = {e['path'] for e in r.json()['mutating_api']}
    for p in ('/api/voice/transcribe', '/api/voice/synthesize', '/api/voice/turn', '/api/voice/cloud-consent'):
        assert p in paths, p
