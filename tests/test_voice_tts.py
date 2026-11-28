# -*- coding: utf-8 -*-
"""Lane3 VOICE (issue #102, R-035): unit-тесты core/voice/tts.py.

Без скачивания моделей: backend_factory — фейк, возвращающий настоящий WAV (stdlib wave).
Проверяем: выбор голоса из каталога, clamp скорости, p95/last метрики в OBS, journal «что сказано»,
валидация ввода, offline (никаких сетевых вызовов — фейк не ходит в сеть).
"""
import base64
import io
import os
import struct
import sys
import wave

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import obs as _obs  # noqa: E402
from core.voice import store as _store  # noqa: E402
from core.voice import tts as _tts  # noqa: E402


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    _obs.reset()
    monkeypatch.setattr(_store, 'VOICE_DIR', str(tmp_path))
    yield tmp_path


def _wav_bytes(seconds=0.05, sample_rate=22050):
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(b'\x00\x00' * int(seconds * sample_rate))
    return buf.getvalue()


class FakeTTSBackend:
    def __init__(self, voice_id):
        self.voice_id = voice_id
        self.sample_rate = 22050
        self.calls = []

    def synthesize(self, text, speed=1.0):
        self.calls.append((text, speed))
        return _wav_bytes()


def _engine(tmp_path):
    made = {}

    def factory(voice_id, info):
        if voice_id not in made:
            made[voice_id] = FakeTTSBackend(voice_id)
        return made[voice_id]

    return _tts.TTSEngine(backend_factory=factory, base_dir=str(tmp_path)), made


def test_synthesize_ok_wav_and_metrics(tmp_path):
    engine, made = _engine(tmp_path)
    r = engine.synthesize('Привет, это тест синтеза речи.')
    assert r['success'] is True
    assert r['format'] == 'wav' and r['voice'] == 'ru-RU-dmitri-medium' and r['speed'] == 1.0
    wav = base64.b64decode(r['audio_b64'])
    assert wav[:4] == b'RIFF' and wav[8:12] == b'WAVE'
    gauges = _obs.snapshot_metrics()['gauges']
    assert 'voice.tts.last_ms' in gauges and 'voice.tts.p95_ms' in gauges
    counters = _obs.snapshot_metrics()['counters']
    assert counters.get('voice.tts.runs:voice=ru-RU-dmitri-medium') == 1
    rows = [j for j in _store.journal_read(base_dir=str(tmp_path)) if j.get('kind') == 'tts']
    assert rows and rows[0]['text'] == 'Привет, это тест синтеза речи.' and rows[0]['voice'] == 'ru-RU-dmitri-medium'


def test_unknown_voice_rejected(tmp_path):
    engine, _ = _engine(tmp_path)
    r = engine.synthesize('текст', voice='no-such-voice')
    assert r['success'] is False and r['code'] == 'unknown_voice'


def test_speed_clamped(tmp_path):
    engine, made = _engine(tmp_path)
    r = engine.synthesize('быстро', speed=10.0)
    assert r['success'] is True and r['speed'] == 2.0
    r2 = engine.synthesize('медленно', speed=0.1)
    assert r2['speed'] == 0.5
    speeds = [c[1] for c in made['ru-RU-dmitri-medium'].calls]
    assert speeds == [2.0, 0.5]


def test_input_validation(tmp_path):
    engine, _ = _engine(tmp_path)
    assert engine.synthesize('')['code'] == 'empty_text'
    assert engine.synthesize('   ')['code'] == 'empty_text'
    assert engine.synthesize('x' * 2001)['code'] == 'text_too_long'


def test_percentile():
    assert _tts.percentile([], 95) is None
    assert _tts.percentile([1, 2, 3, 4], 50) == 2.5
    assert _tts.percentile([10], 95) == 10


def test_list_voices_from_catalog(tmp_path):
    engine, _ = _engine(tmp_path)
    voices = engine.list_voices()
    ids = [v['id'] for v in voices]
    assert 'ru-RU-dmitri-medium' in ids
    assert all(v['installed'] is False for v in voices)


def test_backend_available_probe():
    assert isinstance(_tts.backend_available('piper'), dict)
    assert _tts.backend_available('piper')['available'] in (True, False)
    assert _tts.backend_available('nope')['available'] is False
