# -*- coding: utf-8 -*-
"""Lane16 VOICE (issue #136, §8.4, R-081 mic-канал + R-083 TTS-конфиг): unit + e2e-тесты core/voice/channel.py,
/api/voice/channel/*, /api/voice/voices, /api/voice/tts/config, и local_only-защита в ASRManager.

Синтетический PCM16 (stdlib, без микрофона/моделей): VAD speech_start/speech_end → сегмент → WAV → ASR-fake;
PTT press/release; индикация записи (voice.channel.recording); local_only — cloud клиент НЕ вызывается;
REST: origin-guard (403 без Origin), push/state/reset, voices, tts/config (clamp speed, unknown_voice 400).
"""
import base64
import math
import os
import struct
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
from core.voice import store as _vstore  # noqa: E402
from core.voice import tts as _tts  # noqa: E402
from core.voice import vad as _vad  # noqa: E402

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
    app = FastAPI(title='drmAIcu voice lane16 channel e2e')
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


def _pcm(seconds=0.03, amp=12000, sample_rate=16000, freq=440.0):
    n = int(seconds * sample_rate)
    return b''.join(struct.pack('<h', int(amp * math.sin(2 * math.pi * freq * i / sample_rate))) for i in range(n))


def _silence(seconds=0.03, sample_rate=16000):
    return b'\x00\x00' * int(seconds * sample_rate)


def _fake_asr(audio, language):
    return {'success': True, 'text': 'распознанный текст', 'backend': 'local', 'tier': 'medium',
            'model': 'fake', 'confidence': 0.9, 'elapsed_ms': 7.0}


def _make_channel(tmp_path, **kw):
    vad = _vad.EnergyVAD(energy_threshold=0.05, min_speech_ms=60, hangover_ms=60, frame_ms=30)
    return _channel.MicChannel(asr_fn=_fake_asr, vad=vad, base_dir=str(tmp_path), sample_rate=16000,
                               min_segment_ms=100, max_segment_sec=30.0, **kw)


def test_pcm16_to_wav_roundtrip():
    pcm = _pcm(0.5)
    wav = _channel.pcm16_to_wav(pcm, 16000)
    assert wav[:4] == b'RIFF' and wav[8:12] == b'WAVE'
    assert _channel.wav_duration_sec(wav) == 0.5
    assert _channel.wav_duration_sec(b'not-a-wav', default=0.0) == 0.0


def test_channel_vad_segment_local_only(tmp_path):
    ch = _make_channel(tmp_path)
    for _ in range(3):
        r = ch.feed(_silence())
        assert r['recording'] is False and r['segment'] is None
    events = []
    seg = None
    for _ in range(5):
        r = ch.feed(_pcm())
        events += r['events']
    assert any(e['type'] == 'speech_start' for e in events)
    assert r['recording'] is True and r['vad_state'] == 'speech'
    for _ in range(3):
        r = ch.feed(_silence())
        events += r['events']
        seg = seg or r['segment']
    assert any(e['type'] == 'speech_end' for e in events)
    assert seg is not None
    assert seg is not None and seg['transcript'] == 'распознанный текст'
    assert seg['asr']['backend'] == 'local' and seg['duration_sec'] >= 0.1
    st = ch.state()
    assert st['recording'] is False and st['segments'] == 1 and st['local_only'] is True
    assert st['cloud'].startswith('disabled') and st['last_transcript'] == 'распознанный текст'
    counters = _obs.snapshot_metrics()['counters']
    assert counters.get('voice.channel.segments') == 1
    assert _obs.snapshot_metrics()['gauges'].get('voice.channel.recording') == 0
    journal = _vstore.journal_read(base_dir=str(tmp_path))
    assert any(j.get('kind') == 'channel' and j.get('local_only') is True and j.get('text') == 'распознанный текст' for j in journal)


def test_channel_ptt_flow(tmp_path):
    ch = _make_channel(tmp_path)
    r = ch.feed(b'', ptt=True)
    assert r['recording'] is True and r['ptt'] is True and r['mode'] == 'ptt'
    assert any(e['type'] == 'ptt_on' for e in r['events'])
    r2 = ch.feed(_pcm() * 4, ptt=None)
    assert r2['recording'] is True and r2['ptt'] is True  # PTT удержан — запись продолжается
    assert ch.state()['buffered_bytes'] > 0
    r3 = ch.feed(b'', ptt=False)
    assert r3['recording'] is False and any(e['type'] == 'ptt_off' for e in r3['events'])
    assert r3['segment'] is not None and r3['segment']['mode'] == 'ptt'
    assert r3['segment']['transcript'] == 'распознанный текст'
    assert any(e['type'] == 'segment_done' for e in r3['events'])
    # PTT press/release без звука — сегмент слишком короткий, пропускается
    ch2 = _make_channel(tmp_path)
    ch2.feed(b'', ptt=True)
    r = ch2.feed(b'', ptt=False)
    assert r['segment'] is None and any(e['type'] == 'segment_skipped' for e in r['events'])


def test_channel_reset(tmp_path):
    ch = _make_channel(tmp_path)
    ch.feed(b'', ptt=True)
    ch.feed(_pcm())
    st = ch.reset()
    assert st['recording'] is False and st['segments'] == 0 and st['buffered_bytes'] == 0 and st['ptt'] is False


def test_asr_manager_local_only_blocks_cloud(tmp_path):
    def raising_factory(tier):
        raise RuntimeError('faster-whisper не установлен')

    cloud_calls = []

    def spy_client(url, audio, lang, timeout, key):
        cloud_calls.append(url)
        return {'text': 'cloud text', 'confidence': 0.5}

    _vstore.save_config({'cloud_asr': {'enabled': True, 'provider': 'groq',
                                        'url': 'https://api.groq.com/openai/v1/audio/transcriptions'}},
                        base_dir=str(tmp_path))
    mgr = _asr.ASRManager(backend_factory=raising_factory, cloud_client=spy_client,
                          base_dir=str(tmp_path), resources_fn=lambda: {'vram': {'supported': False}})
    r_local = mgr.transcribe(b'RIFFxx', consent={'enabled': True}, local_only=True)
    assert r_local['success'] is False and r_local['code'] == 'local_asr_failed' and r_local['local_only'] is True
    assert cloud_calls == [], 'local_only: cloud fallback не вызывается, аудио не уходит в облако'
    r_cloud = mgr.transcribe(b'RIFFxx', consent={'enabled': True}, local_only=False)
    assert r_cloud['success'] is True and r_cloud['backend'] == 'cloud' and r_cloud['text'] == 'cloud text'
    assert cloud_calls == ['https://api.groq.com/openai/v1/audio/transcriptions']


@pytest.fixture
def channel_app(tmp_path, monkeypatch):
    ch = _make_channel(tmp_path)
    monkeypatch.setattr(_channel, 'get_channel', lambda: ch)
    return ch


def test_api_channel_state_read_only(client, channel_app):
    r = client.get('/api/voice/channel/state')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['channel']['local_only'] is True
    assert data['channel']['recording'] is False and 'cloud' in data['channel']


def test_api_channel_push_guard_and_flow(client, channel_app):
    r = client.post('/api/voice/channel/push', json={'chunk_b64': base64.b64encode(_silence()).decode('ascii')})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    r = client.post('/api/voice/channel/reset', json={})
    assert r.status_code == 403
    r = client.post('/api/voice/channel/push', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'empty_chunk'
    r = client.post('/api/voice/channel/push', json={'chunk_b64': '!!!'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'invalid_base64'
    r = client.post('/api/voice/channel/push', json={'chunk_b64': base64.b64encode(_silence()).decode('ascii')}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['recording'] is False
    r = client.post('/api/voice/channel/push', json={'ptt': True}, headers=GOOD_ORIGIN)
    assert r.json()['success'] is True and r.json()['recording'] is True and r.json()['channel']['ptt'] is True
    loud = base64.b64encode(_pcm() * 4).decode('ascii')
    r = client.post('/api/voice/channel/push', json={'chunk_b64': loud}, headers=GOOD_ORIGIN)
    assert r.json()['recording'] is True and r.json()['channel']['buffered_bytes'] > 0
    r = client.post('/api/voice/channel/push', json={'ptt': False}, headers=GOOD_ORIGIN)
    assert r.json()['recording'] is False
    seg = r.json()['segment']
    assert seg is not None and seg['transcript'] == 'распознанный текст' and seg['asr']['backend'] == 'local'
    st = client.get('/api/voice/channel/state').json()['channel']
    assert st['segments'] == 1 and st['local_only'] is True
    r = client.post('/api/voice/channel/reset', json={}, headers=GOOD_ORIGIN)
    assert r.json()['channel']['segments'] == 0


class FakeTTSEngine:
    def status(self):
        return {'enabled': True, 'voice': 'ru-RU-dmitri-medium', 'speed': 1.0, 'min_speed': 0.5, 'max_speed': 2.0,
                'voices': [{'id': 'ru-RU-dmitri-medium', 'language': 'ru', 'quality': 'medium', 'url': '', 'installed': False, 'bytes': 0},
                           {'id': 'ru-RU-irina-medium', 'language': 'ru', 'quality': 'medium', 'url': '', 'installed': False, 'bytes': 0}]}

    def list_voices(self):
        return self.status()['voices']

    def synthesize(self, text, voice=None, speed=None):
        return {'success': True, 'audio_b64': base64.b64encode(b'RIFFfake').decode('ascii'), 'format': 'wav',
                'voice': voice or 'ru-RU-dmitri-medium', 'speed': speed or 1.0, 'elapsed_ms': 5.0}


def test_api_voices_and_tts_config(client, tmp_path, monkeypatch):
    monkeypatch.setattr(_tts, 'get_engine', lambda: FakeTTSEngine())
    r = client.get('/api/voice/voices')
    assert r.status_code == 200
    tts = r.json()['tts']
    assert tts['enabled'] is True and {v['id'] for v in tts['voices']} >= {'ru-RU-dmitri-medium', 'ru-RU-irina-medium'}
    r = client.post('/api/voice/tts/config', json={'speed': 1.5})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    r = client.post('/api/voice/tts/config', json={'voice': 'no-such-voice'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'unknown_voice'
    r = client.post('/api/voice/tts/config', json={'speed': 99.0}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['tts']['speed'] == 2.0  # clamp max_speed
    r = client.post('/api/voice/tts/config', json={'voice': 'ru-RU-irina-medium', 'enabled': False, 'speak_answers': False},
                    headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['tts']['voice'] == 'ru-RU-irina-medium' and data['tts']['enabled'] is False
    assert data['loop']['synthesize_answers'] is False
    cfg = _vstore.load_config(base_dir=str(tmp_path))
    assert cfg['tts']['enabled'] is False and cfg['loop']['synthesize_answers'] is False
    journal = _vstore.journal_read(base_dir=str(tmp_path))
    assert any(j.get('kind') == 'tts_config' for j in journal)
    r = client.post('/api/voice/tts/config', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'empty_patch'


def test_tts_engine_disabled_short_circuits(tmp_path):
    _vstore.save_config({'tts': {'enabled': False}}, base_dir=str(tmp_path))
    engine = _tts.TTSEngine(backend_factory=lambda voice_id, info: None, base_dir=str(tmp_path))
    r = engine.synthesize('привет')
    assert r['success'] is False and r['code'] == 'tts_disabled'
    st = engine.status()
    assert st['enabled'] is False and isinstance(st['voices'], list)


def test_security_audit_lists_channel_routes(client):
    paths = {e['path'] for e in client.get('/api/security/audit').json()['mutating_api']}
    assert '/api/voice/channel/push' in paths and '/api/voice/channel/reset' in paths and '/api/voice/tts/config' in paths
