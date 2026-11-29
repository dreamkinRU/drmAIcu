# -*- coding: utf-8 -*-
"""Lane25 VOICE-DIALOG (issue #155, §8.4, R-084): unit + e2e-тесты core/voice/wakeword.py,
core/voice/channel.py (barge-in + DialogSession) и api/routes_voice_session.py (/api/voice/session/*).

Фейки без скачивания моделей: detector wake word (scores), ASR-fn, loop, admit/release VRAM-claims, clock.
Сценарии: wake word opt-in (ВЫКЛ по умолчанию) + refractory + available/reason; сессия dialog (VAD → сегмент →
ASR local_only → turn → TTS audio, несколько реплик без PTT, таймаут молчания); barge-in (речь во время TTS →
событие barge_in + loop.interrupt()); wake-режим (armed → wake word → окно диалога → re-arm); VRAM-claims
(consumer 'voice', downgrade на small при отказе, vram_exhausted); idle_unload (простой → release claims);
REST: origin-guard 403 без Origin, start/stop/push/interrupt/playback/config, 400 session_inactive/invalid_base64,
security/audit видит mutating session-маршруты.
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
from core.voice import channel as _channel  # noqa: E402
from core.voice import store as _vstore  # noqa: E402
from core.voice import vad as _vad  # noqa: E402
from core.voice import wakeword as _ww  # noqa: E402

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
    app = FastAPI(title='drmAIcu voice lane25 dialog e2e')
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


def _b64(chunk):
    return base64.b64encode(chunk).decode('ascii')


def _fake_asr(audio, language):
    return {'success': True, 'text': 'распознанный текст', 'backend': 'local', 'tier': 'medium',
            'model': 'fake', 'confidence': 0.9, 'elapsed_ms': 7.0}


class FakeWW:
    def __init__(self, scores=None, available=True, reason='ok'):
        self.scores = list(scores or [])
        self.calls = 0
        self._available = available
        self._reason = reason

    def feed(self, chunk, enabled=None):
        self.calls += 1
        score = self.scores.pop(0) if self.scores else 0.0
        if score >= 0.5:
            return [{'type': 'wake_word', 'ts': 0.0, 'score': score, 'model': 'fake-ww'}]
        return []

    def reset(self):
        pass

    def status(self):
        return {'enabled': False, 'model': 'fake-ww', 'backend': 'openwakeword', 'threshold': 0.5,
                'refractory_ms': 2000, 'vram_gb': 0.05, 'installed': self._available,
                'available': self._available, 'reason': self._reason}


class FakeLoop:
    def __init__(self, with_audio=True):
        self.turns = []
        self.interrupted = 0
        self._with_audio = with_audio

    def run_turn(self, text, confirmation_token=None, synthesize=None):
        self.turns.append(text)
        return {'success': True, 'correlation_id': 't-1', 'transcript': text, 'intent': 'answer',
                'capability': None, 'confirmation_required': False, 'answer': 'ок: ' + text[:10],
                'audio_b64': base64.b64encode(b'RIFFfake').decode('ascii') if self._with_audio else None,
                'e2e_ms': 12.0}

    def interrupt(self):
        self.interrupted += 1


def _admit_recorder(calls, fail_reasons=None):
    fail_reasons = fail_reasons or set()

    def admit(consumer, vram_gb, model='', **kw):
        calls.append({'consumer': consumer, 'vram_gb': vram_gb, 'model': model})
        if len(calls) in fail_reasons:
            return {'ok': False, 'reason': 'vram', 'error': 'no free vram'}
        return {'ok': True, 'claim_id': 'claim-%d' % len(calls), 'vram_unknown': True}

    return admit


def _release_recorder(released):
    def release(claim_id):
        released.append(claim_id)
        return {'ok': True, 'released': claim_id}

    return release


def _make_session(tmp_path, clock, ww=None, loop=None, admit=None, release=None):
    vad = _vad.EnergyVAD(energy_threshold=0.05, min_speech_ms=60, hangover_ms=60, frame_ms=30)
    ch = _channel.MicChannel(asr_fn=_fake_asr, vad=vad, base_dir=str(tmp_path), sample_rate=16000,
                             min_segment_ms=100, max_segment_sec=30.0)
    calls, released = [], []
    return _channel.DialogSession(
        channel=ch,
        wakeword=ww if ww is not None else FakeWW(),
        loop=loop if loop is not None else FakeLoop(),
        base_dir=str(tmp_path),
        admit_fn=admit or _admit_recorder(calls),
        release_fn=release or _release_recorder(released),
        now_fn=lambda: clock[0],
    ), calls, released


def _counter(counters, prefix):
    return sum(v for k, v in counters.items() if k == prefix or k.startswith(prefix + ':'))


def _speech_turn(sess):
    """Прогон речи через VAD до сегмента+turn: 5 громких кадров + тихие (сегмент — на кадре speech_end)."""
    r = None
    for _ in range(5):
        r = sess.feed(_pcm())
    for _ in range(4):
        r = sess.feed(_silence())
        if r.get('segment') or r.get('turn'):
            return r
    return r


# ---------------------------------------------------------------- WakeWordEngine


def test_wakeword_disabled_by_default(tmp_path):
    eng = _ww.WakeWordEngine(detector=lambda chunk: 0.99, base_dir=str(tmp_path), now_fn=lambda: 1.0)
    assert eng.enabled is False
    assert eng.feed(_pcm()) == []
    st = eng.status()
    assert st['enabled'] is False and 'available' in st and 'reason' in st


def test_wakeword_threshold_and_refractory(tmp_path):
    clock = [1000.0]
    _vstore.save_config({'vad': {'wake_word': {'enabled': True, 'threshold': 0.5, 'refractory_ms': 1000}}},
                        base_dir=str(tmp_path))
    scores = iter([0.9, 0.9, 0.9, 0.1])
    eng = _ww.WakeWordEngine(detector=lambda chunk: next(scores), base_dir=str(tmp_path), now_fn=lambda: clock[0])
    e1 = eng.feed(_pcm())
    assert len(e1) == 1 and e1[0]['type'] == 'wake_word' and e1[0]['score'] == 0.9
    clock[0] += 0.5
    assert eng.feed(_pcm()) == []  # refractory 1000 мс не пройден
    clock[0] += 0.6
    e3 = eng.feed(_pcm())
    assert len(e3) == 1 and e3[0]['type'] == 'wake_word'  # 1100 мс >= refractory
    clock[0] += 2.0
    assert eng.feed(_pcm()) == []  # score 0.1 < threshold
    counters = _obs.snapshot_metrics()['counters']
    assert _counter(counters, 'voice.wakeword.hits') == 2


def test_wakeword_status_unavailable_reasons(tmp_path, monkeypatch):
    eng = _ww.WakeWordEngine(detector=lambda chunk: 0.0, base_dir=str(tmp_path))
    monkeypatch.setattr(_vad, 'wakeword_available', lambda: {'available': False, 'detail': 'openwakeword не установлен: boom'})
    st = eng.status()
    assert st['available'] is False and 'boom' in st['reason'] and st['installed'] is False
    monkeypatch.setattr(_vad, 'wakeword_available', lambda: {'available': True, 'detail': 'ok'})
    st = eng.status()
    assert st['available'] is False and 'не скачана' in st['reason']  # файла модели нет в tmp
    os.makedirs(os.path.join(str(tmp_path), 'models', 'wakeword'), exist_ok=True)
    with open(os.path.join(str(tmp_path), 'models', 'wakeword', 'hey_jarvis.onnx'), 'wb') as f:
        f.write(b'ONNX')
    st = eng.status()
    assert st['available'] is True and st['installed'] is True and st['reason'] == 'ok'
    assert st['model'] == 'hey_jarvis' and st['vram_gb'] > 0


# ---------------------------------------------------------------- DialogSession: dialog mode


def test_session_inactive_feed(tmp_path):
    clock = [1000.0]
    sess, _, _ = _make_session(tmp_path, clock)
    r = sess.feed(_pcm())
    assert r['success'] is False and r['code'] == 'session_inactive'
    assert sess.state()['active'] is False and sess.state()['state'] == 'idle'


def test_session_dialog_turn_and_multi_reply(tmp_path):
    clock = [1000.0]
    loop = FakeLoop()
    sess, calls, released = _make_session(tmp_path, clock, loop=loop)
    r = sess.start()
    assert r['success'] is True and r['session']['active'] is True
    assert r['session']['state'] == 'listening'
    assert calls and calls[0]['consumer'] == 'voice' and calls[0]['vram_gb'] == 2.5  # medium tier
    assert len(r['claims']) == 1 and r['asr_tier'] == 'medium'
    assert sess.state()['barge_in'] is True and sess.state()['auto_continue'] is True
    r = _speech_turn(sess)
    assert r['segment'] is not None and r['segment']['transcript'] == 'распознанный текст'
    assert r['turn'] is not None and r['turn']['success'] is True and r['turn']['audio_b64']
    st = r['session']
    assert st['speaking'] is True and st['state'] == 'speaking' and st['turns'] == 1
    assert st['last_turn']['transcript'] == 'распознанный текст' and st['last_turn']['has_audio'] is True
    assert any(e['type'] == 'turn_done' for e in r['events'])
    assert loop.turns == ['распознанный текст']
    r = sess.playback_ended()
    assert r['session']['state'] == 'listening' and r['session']['speaking'] is False  # auto_continue: ждём следующую реплику без PTT
    r = _speech_turn(sess)
    assert r['session']['turns'] == 2 and r['session']['state'] == 'speaking'  # вторая репликa подряд
    journal = _vstore.journal_read(base_dir=str(tmp_path))
    assert any(j.get('kind') == 'session' and j.get('action') == 'start' for j in journal)
    assert sum(1 for j in journal if j.get('kind') == 'session_turn') == 2
    r = sess.stop()
    assert r['success'] is True and r['session']['active'] is False and r['session']['state'] == 'idle'
    assert released == ['claim-1']
    counters = _obs.snapshot_metrics()['counters']
    assert _counter(counters, 'voice.session.starts') == 1 and _counter(counters, 'voice.session.stops') == 1
    assert _counter(counters, 'voice.session.turns') == 2


def test_session_barge_in_during_tts(tmp_path):
    clock = [1000.0]
    loop = FakeLoop()
    sess, _, _ = _make_session(tmp_path, clock, loop=loop)
    sess.start()
    r = _speech_turn(sess)
    assert r['session']['speaking'] is True
    r = sess.feed(_pcm() * 4)  # речь во время TTS
    assert any(e['type'] == 'barge_in' for e in r['events'])
    assert r['session']['speaking'] is False and r['session']['state'] == 'listening'
    assert loop.interrupted == 1
    counters = _obs.snapshot_metrics()['counters']
    assert _counter(counters, 'voice.session.barge_in') == 1 and _counter(counters, 'voice.channel.barge_in') == 1
    r = sess.interrupt(reason='user')  # ручной barge-in вне speaking — no-op по флагу, но success
    assert r['success'] is True
    journal = _vstore.journal_read(base_dir=str(tmp_path))
    assert any(j.get('kind') == 'session' and j.get('action') == 'barge_in' for j in journal)


def test_session_barge_in_disabled(tmp_path):
    clock = [1000.0]
    sess, _, _ = _make_session(tmp_path, clock)
    r = sess.start(barge_in=False)
    assert r['session']['barge_in'] is False
    _speech_turn(sess)
    assert sess.state()['speaking'] is True
    r = sess.feed(_pcm() * 4)
    assert not any(e['type'] == 'barge_in' for e in r['events'])
    assert sess.state()['speaking'] is True


def test_session_wake_mode_flow(tmp_path):
    clock = [1000.0]
    _vstore.save_config({'dialog': {'session_timeout_sec': 5.0}}, base_dir=str(tmp_path))
    ww = FakeWW(scores=[0.0, 0.0, 0.95])
    sess, calls, _ = _make_session(tmp_path, clock, ww=ww)
    r = sess.start(mode='wake')
    assert r['success'] is True and r['session']['state'] == 'armed'
    assert len(r['claims']) == 2  # ASR + wakeword claim
    r = sess.feed(_silence())
    assert r['recording'] is False and r['session']['state'] == 'armed' and r['events'] == []
    r = sess.feed(_silence())
    assert r['session']['state'] == 'armed'
    r = sess.feed(_pcm())  # score 0.95 -> wake word
    assert any(e['type'] == 'wake_word' for e in r['events'])
    assert any(e['type'] == 'dialog_open' for e in r['events'])
    assert r['session']['state'] == 'listening'
    r = _speech_turn(sess)
    assert r['turn'] is not None and r['session']['state'] == 'speaking'
    r = sess.playback_ended()
    assert r['session']['state'] == 'listening'  # окно диалога открыто
    clock[0] += 10.0  # окно (session_timeout_sec=5) истекло
    r = sess.feed(_silence())
    assert any(e['type'] == 'wake_window_expired' for e in r['events'])
    assert r['session']['state'] == 'armed' and r['session']['active'] is True


def test_session_wake_unavailable(tmp_path):
    clock = [1000.0]
    ww = FakeWW(available=False, reason='модель wake word не скачана: fake-ww')
    sess, calls, _ = _make_session(tmp_path, clock, ww=ww)
    r = sess.start(wake_word=True)
    assert r['success'] is False and r['code'] == 'wakeword_unavailable'
    assert 'не скачана' in r['error'] and r['wakeword']['available'] is False
    assert sess.state()['active'] is False and calls == []


def test_session_vram_downgrade_then_exhausted(tmp_path):
    clock = [1000.0]
    calls, released = [], []
    sess = _channel.DialogSession(
        channel=_channel.MicChannel(asr_fn=_fake_asr, vad=_vad.EnergyVAD(energy_threshold=0.05, min_speech_ms=60, hangover_ms=60),
                                    base_dir=str(tmp_path), min_segment_ms=100),
        wakeword=FakeWW(), loop=FakeLoop(), base_dir=str(tmp_path),
        admit_fn=_admit_recorder(calls, fail_reasons={1}), release_fn=_release_recorder(released),
        now_fn=lambda: clock[0])
    r = sess.start()
    assert r['success'] is True and r['asr_tier'] == 'small'  # downgrade medium -> small
    assert [c['vram_gb'] for c in calls] == [2.5, 1.0]
    sess.stop()
    calls.clear()
    sess2 = _channel.DialogSession(
        channel=_channel.MicChannel(asr_fn=_fake_asr, vad=_vad.EnergyVAD(energy_threshold=0.05, min_speech_ms=60, hangover_ms=60),
                                    base_dir=str(tmp_path), min_segment_ms=100),
        wakeword=FakeWW(), loop=FakeLoop(), base_dir=str(tmp_path),
        admit_fn=_admit_recorder(calls, fail_reasons={1, 2}), release_fn=_release_recorder(released),
        now_fn=lambda: clock[0])
    r = sess2.start()
    assert r['success'] is False and r['code'] == 'vram_exhausted'
    assert sess2.state()['active'] is False


def test_session_idle_unload_releases_claims(tmp_path):
    clock = [1000.0]
    _vstore.save_config({'dialog': {'idle_unload_sec': 5.0}}, base_dir=str(tmp_path))
    sess, calls, released = _make_session(tmp_path, clock)
    r = sess.start()
    assert r['success'] is True and len(r['claims']) == 1
    clock[0] += 10.0
    r = sess.feed(_silence())
    assert any(e['type'] == 'idle_unload' for e in r['events'])
    assert r['session']['active'] is False
    assert released == ['claim-1'] and sess.state()['claims'] == []
    counters = _obs.snapshot_metrics()['counters']
    assert _counter(counters, 'voice.session.idle_unload') == 1


def test_session_timeout_stops_dialog(tmp_path):
    clock = [1000.0]
    _vstore.save_config({'dialog': {'session_timeout_sec': 5.0, 'idle_unload_sec': 60.0}}, base_dir=str(tmp_path))
    sess, _, released = _make_session(tmp_path, clock)
    sess.start()
    clock[0] += 10.0
    r = sess.feed(_silence())
    assert any(e['type'] == 'session_timeout' for e in r['events'])
    assert r['session']['active'] is False and released == ['claim-1']


# ---------------------------------------------------------------- REST e2e


@pytest.fixture
def session_app(tmp_path, monkeypatch):
    clock = [1000.0]
    sess, calls, released = _make_session(tmp_path, clock, loop=FakeLoop())
    monkeypatch.setattr(_channel, 'get_session', lambda: sess)
    sess._test_clock = clock
    sess._test_calls = calls
    sess._test_released = released
    return sess


def test_api_session_state_and_wakeword_read_only(client, session_app):
    r = client.get('/api/voice/session/state')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['session']['active'] is False and data['session']['state'] == 'idle'
    assert data['session']['local_only'] is True
    r = client.get('/api/voice/session/wakeword')
    assert r.status_code == 200
    ww = r.json()['wakeword']
    assert ww['enabled'] is False and 'available' in ww and 'reason' in ww and 'model' in ww


def test_api_session_guard_and_flow(client, session_app):
    r = client.post('/api/voice/session/start', json={})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    for path in ('/api/voice/session/stop', '/api/voice/session/push', '/api/voice/session/interrupt',
                 '/api/voice/session/playback', '/api/voice/session/config'):
        r = client.post(path, json={})
        assert r.status_code == 403, path
    r = client.post('/api/voice/session/push', json={'chunk_b64': _b64(_silence())}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'session_inactive'
    r = client.post('/api/voice/session/push', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'empty_chunk'
    r = client.post('/api/voice/session/push', json={'chunk_b64': '!!!'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'invalid_base64'
    r = client.post('/api/voice/session/start', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    assert r.json()['session']['active'] is True and r.json()['session']['state'] == 'listening'
    assert len(r.json()['claims']) == 1
    r = client.post('/api/voice/session/push', json={'ptt': True}, headers=GOOD_ORIGIN)
    assert r.json()['recording'] is True
    r = client.post('/api/voice/session/push', json={'chunk_b64': _b64(_pcm() * 4)}, headers=GOOD_ORIGIN)
    assert r.json()['recording'] is True
    r = client.post('/api/voice/session/push', json={'ptt': False}, headers=GOOD_ORIGIN)
    data = r.json()
    assert data['success'] is True
    assert data['segment'] is not None and data['segment']['transcript'] == 'распознанный текст'
    assert data['turn'] is not None and data['turn']['audio_b64']
    assert data['session']['speaking'] is True and data['session']['state'] == 'speaking'
    r = client.post('/api/voice/session/interrupt', json={'reason': 'test'}, headers=GOOD_ORIGIN)
    assert r.json()['success'] is True and any(e['type'] == 'barge_in' for e in r.json()['events'])
    assert r.json()['session']['speaking'] is False
    r = client.post('/api/voice/session/playback', json={'ended': True}, headers=GOOD_ORIGIN)
    assert r.json()['success'] is True and r.json()['session']['state'] == 'listening'
    r = client.get('/api/voice/session/state')
    assert r.json()['session']['turns'] == 1 and r.json()['session']['active'] is True
    r = client.post('/api/voice/session/stop', json={}, headers=GOOD_ORIGIN)
    assert r.json()['success'] is True and r.json()['session']['active'] is False
    assert session_app._test_released == ['claim-1']


def test_api_session_wake_unavailable_and_config(client, session_app, tmp_path, monkeypatch):
    monkeypatch.setattr(session_app, '_ww', FakeWW(available=False, reason='нет модели'))
    r = client.post('/api/voice/session/start', json={'mode': 'wake'}, headers=GOOD_ORIGIN)
    assert r.json()['success'] is False and r.json()['code'] == 'wakeword_unavailable'
    r = client.post('/api/voice/session/config', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'empty_patch'
    r = client.post('/api/voice/session/config', json={'threshold': 5.0}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'invalid_threshold'
    r = client.post('/api/voice/session/config',
                    json={'wake_word_enabled': True, 'threshold': 0.6, 'barge_in': False,
                          'session_timeout_sec': 15, 'idle_unload_sec': 45, 'max_turns': 7},
                    headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    assert r.json()['wake_word']['enabled'] is True and r.json()['wake_word']['threshold'] == 0.6
    assert r.json()['dialog']['barge_in'] is False and r.json()['dialog']['session_timeout_sec'] == 15.0
    cfg = _vstore.load_config(base_dir=str(tmp_path))
    assert cfg['vad']['wake_word']['enabled'] is True and cfg['dialog']['max_turns'] == 7
    journal = _vstore.journal_read(base_dir=str(tmp_path))
    assert any(j.get('kind') == 'session_config' for j in journal)


def test_security_audit_lists_session_routes(client):
    paths = {e['path'] for e in client.get('/api/security/audit').json()['mutating_api']}
    for p in ('/api/voice/session/start', '/api/voice/session/stop', '/api/voice/session/push',
              '/api/voice/session/interrupt', '/api/voice/session/playback', '/api/voice/session/config'):
        assert p in paths, p
