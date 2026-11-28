# -*- coding: utf-8 -*-
"""core.voice.vad — R-034: VAD + push-to-talk + опциональный wake word (openWakeWord).

Локально, без облака. Energy-VAD — stdlib-only (PCM16 RMS по кадрам), state machine
silence -> speech -> silence с hangover; короткие «speech»-сегменты считаются false-trigger'ами
(counter voice.vad.false_triggers). Push-to-talk — явный press/release. Wake word — openWakeWord,
lazy import, по умолчанию ВЫКЛ (config vad.wake_word.enabled=false); при отсутствии модели/пакета —
недоступен с причиной. Метрики OBS-01: voice.vad.frames / voice.vad.speech_frames / gauges rms.
"""
import math
import struct
import threading
import time

from core import obs as _obs
from . import store as _store


def pcm16_rms(chunk):
    """RMS нормированный 0..1 для PCM16 mono little-endian."""
    if not chunk:
        return 0.0
    n = len(chunk) // 2
    if n == 0:
        return 0.0
    samples = struct.unpack('<%dh' % n, chunk[:n * 2])
    acc = 0.0
    for s in samples:
        acc += float(s) * float(s)
    return math.sqrt(acc / n) / 32768.0


class EnergyVAD:
    """Energy-based VAD: feed(chunk) -> список событий speech_start/speech_end."""

    def __init__(self, sample_rate=16000, energy_threshold=0.02, min_speech_ms=250,
                 hangover_ms=400, frame_ms=30):
        self.sample_rate = int(sample_rate)
        self.energy_threshold = float(energy_threshold)
        self.min_speech_ms = int(min_speech_ms)
        self.hangover_ms = int(hangover_ms)
        self.frame_ms = int(frame_ms)
        self._lock = threading.RLock()
        self._state = 'silence'
        self._speech_frames = 0
        self._silence_frames = 0
        self._segment_start = None
        self._false_triggers = 0

    def _frames_for(self, ms):
        return max(1, int(ms / self.frame_ms))

    def feed(self, chunk):
        rms = pcm16_rms(chunk)
        _obs.gauge('voice.vad.rms.last', round(rms, 5))
        _obs.inc('voice.vad.frames')
        is_speech = rms >= self.energy_threshold
        events = []
        with self._lock:
            if is_speech:
                _obs.inc('voice.vad.speech_frames')
                self._silence_frames = 0
                if self._state == 'silence':
                    self._state = 'candidate'
                    self._speech_frames = 1
                    self._segment_start = time.time()
                else:
                    self._speech_frames += 1
                    if self._state == 'candidate' and self._speech_frames >= self._frames_for(self.min_speech_ms):
                        self._state = 'speech'
                        events.append({'type': 'speech_start', 'ts': time.time(), 'rms': round(rms, 5)})
            else:
                self._speech_frames = 0
                if self._state in ('speech', 'candidate'):
                    self._silence_frames += 1
                    if self._silence_frames >= self._frames_for(self.hangover_ms):
                        seg_ms = int((time.time() - (self._segment_start or time.time())) * 1000)
                        if self._state == 'candidate' or seg_ms < self.min_speech_ms:
                            self._false_triggers += 1
                            _obs.inc('voice.vad.false_triggers')
                        events.append({'type': 'speech_end', 'ts': time.time(), 'segment_ms': seg_ms})
                        self._state = 'silence'
                        self._segment_start = None
        return events

    @property
    def state(self):
        with self._lock:
            return self._state

    @property
    def false_triggers(self):
        with self._lock:
            return self._false_triggers

    def reset(self):
        with self._lock:
            self._state = 'silence'
            self._speech_frames = 0
            self._silence_frames = 0
            self._segment_start = None


class PushToTalk:
    """Push-to-talk: press() -> запись, release() -> стоп."""

    def __init__(self):
        self._lock = threading.RLock()
        self._recording = False

    def press(self):
        with self._lock:
            self._recording = True
        _obs.emit('voice.vad.ptt', 'push-to-talk ON')
        return True

    def release(self):
        with self._lock:
            self._recording = False
        _obs.emit('voice.vad.ptt', 'push-to-talk OFF')
        return False

    @property
    def recording(self):
        with self._lock:
            return self._recording


def wakeword_available():
    try:
        import openwakeword  # noqa: F401
        return {'available': True, 'detail': 'openwakeword установлен'}
    except Exception as e:
        return {'available': False, 'detail': 'openwakeword не установлен: %s' % str(e)[:120]}


class WakeWord:
    """Опциональный wake word (openWakeWord, lazy). По умолчанию ВЫКЛ — см. config vad.wake_word.enabled."""

    def __init__(self, enabled=False, base_dir=None, model_name='hey_jarvis'):
        self._base_dir = base_dir
        self.enabled = bool(enabled)
        self.model_name = model_name
        self._model = None
        self._available = False
        self._reason = 'disabled'
        if self.enabled:
            info = wakeword_available()
            if not info['available']:
                self._reason = info['detail']
            else:
                self._available = True
                self._reason = 'ok'

    @property
    def available(self):
        return self._available

    @property
    def reason(self):
        return self._reason

    def detect(self, chunk):
        """Score 0..1 для кадра; 0.0 когда wake word выключен/недоступен."""
        if not (self.enabled and self._available):
            return 0.0
        try:
            import numpy as np
            import openwakeword.model as oww
            if self._model is None:
                self._model = oww.Model(wakeword_models=[self.model_name])
            scores = self._model.predict(np.frombuffer(chunk, dtype=np.int16))
            return float(max(scores.values())) if scores else 0.0
        except Exception as e:
            self._reason = str(e)[:120]
            self._available = False
            return 0.0


def make_vad(cfg=None, base_dir=None):
    cfg = cfg or _store.load_config(base_dir)
    vad_cfg = cfg.get('vad') or {}
    return EnergyVAD(
        sample_rate=int(vad_cfg.get('sample_rate', 16000)),
        energy_threshold=float(vad_cfg.get('energy_threshold', 0.02)),
        min_speech_ms=int(vad_cfg.get('min_speech_ms', 250)),
        hangover_ms=int(vad_cfg.get('hangover_ms', 400)),
        frame_ms=int(vad_cfg.get('frame_ms', 30)),
    )
