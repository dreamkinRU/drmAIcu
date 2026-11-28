# -*- coding: utf-8 -*-
"""Lane3 VOICE (issue #102, R-034): unit-тесты core/voice/vad.py.

Energy-VAD на синтетическом PCM16 (stdlib-only, без моделей): speech_start/speech_end,
false-trigger counter, push-to-talk, wake word по умолчанию ВЫКЛ/недоступен без openwakeword.
"""
import math
import os
import struct
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import obs as _obs  # noqa: E402
from core.voice import vad as _vad  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_obs():
    _obs.reset()
    yield


def _pcm_chunk(seconds=0.03, freq=440.0, amp=12000, sample_rate=16000):
    n = int(seconds * sample_rate)
    frames = b''.join(
        struct.pack('<h', int(amp * math.sin(2 * math.pi * freq * i / sample_rate)))
        for i in range(n)
    )
    return frames


def _silence(seconds=0.03, sample_rate=16000):
    return b'\x00\x00' * int(seconds * sample_rate)


def test_pcm16_rms_silence_and_speech():
    assert _vad.pcm16_rms(b'') == 0.0
    assert _vad.pcm16_rms(_silence(0.03)) == 0.0
    rms = _vad.pcm16_rms(_pcm_chunk(amp=12000))
    assert 0.2 < rms < 0.6


def test_energy_vad_speech_start_and_end():
    vad = _vad.EnergyVAD(energy_threshold=0.05, min_speech_ms=60, hangover_ms=60, frame_ms=30)
    events = []
    for _ in range(10):
        events += vad.feed(_silence())
    assert events == [] and vad.state == 'silence'
    for _ in range(5):
        events += vad.feed(_pcm_chunk(amp=20000))
    assert any(e['type'] == 'speech_start' for e in events)
    assert vad.state == 'speech'
    events = []
    for _ in range(5):
        events += vad.feed(_silence())
    assert any(e['type'] == 'speech_end' for e in events)
    assert vad.state == 'silence'


def test_short_burst_counts_as_false_trigger():
    vad = _vad.EnergyVAD(energy_threshold=0.05, min_speech_ms=250, hangover_ms=60, frame_ms=30)
    vad.feed(_pcm_chunk(amp=20000))
    for _ in range(5):
        vad.feed(_silence())
    assert vad.false_triggers == 1
    assert _obs.snapshot_metrics()['counters'].get('voice.vad.false_triggers') == 1


def test_push_to_talk():
    ptt = _vad.PushToTalk()
    assert ptt.recording is False
    assert ptt.press() is True and ptt.recording is True
    assert ptt.release() is False and ptt.recording is False


def test_wakeword_disabled_by_default():
    ww = _vad.WakeWord(enabled=False)
    assert ww.available is False and ww.detect(b'\x00\x01') == 0.0


def test_wakeword_unavailable_without_package():
    ww = _vad.WakeWord(enabled=True)
    if not _vad.wakeword_available()['available']:
        assert ww.available is False
        assert ww.detect(b'\x00\x01') == 0.0


def test_make_vad_uses_config(tmp_path, monkeypatch):
    from core.voice import store as _store
    monkeypatch.setattr(_store, 'VOICE_DIR', str(tmp_path))
    _store.save_config({'vad': {'energy_threshold': 0.5, 'sample_rate': 8000}}, base_dir=str(tmp_path))
    vad = _vad.make_vad(base_dir=str(tmp_path))
    assert vad.sample_rate == 8000 and vad.energy_threshold == 0.5
