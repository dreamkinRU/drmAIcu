# -*- coding: utf-8 -*-
"""core.voice.channel — R-081 (lane16 VOICE, issue #136, §8.4): микрофонный канал (VAD + push-to-talk) → полное локальное распознавание.

MicChannel: PCM16-кадры (16 кГц mono) → EnergyVAD (speech_start/speech_end, R-034) или PTT (press/release)
→ сегмент → WAV (stdlib wave) → ASR local_only=True: аудио НЕ покидает машину, никаких скрытых внешних вызовов
(cloud ASR — только явный opt-in R-037 и только вне канала). Постоянная индикация записи — state()['recording']
(gauge voice.channel.recording 0/1): true во время VAD-speech или удержания PTT.
Метрики OBS-01: voice.channel.frames / voice.channel.segments / voice.channel.ptt, gauges voice.channel.recording /
voice.channel.segment_ms. Журнал kind 'channel' (redaction SEC-02). stdlib-only на import; ASR — инъекция asr_fn.
"""
import io
import threading
import time
import wave

from core import obs as _obs
from . import asr as _asr
from . import store as _store
from . import vad as _vad


def pcm16_to_wav(pcm, sample_rate=16000):
    """PCM16 mono little-endian -> WAV bytes (stdlib wave, без внешних зависимостей)."""
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sample_rate))
        w.writeframes(bytes(pcm or b''))
    return buf.getvalue()


def wav_duration_sec(wav_bytes, default=None):
    """Длительность WAV из заголовка (frames/framerate); default при нечитаемом заголовке."""
    try:
        with wave.open(io.BytesIO(wav_bytes), 'rb') as r:
            rate = r.getframerate() or 1
            return round(r.getnframes() / float(rate), 3)
    except Exception:
        return default


class MicChannel:
    """Микрофонный канал: feed(chunk, ptt=None, transcribe=True) → {'recording', 'mode', 'vad_state', 'ptt', 'events', 'segment'}.

    ptt=True/False — push-to-talk press/release (может идти с пустым chunk); ptt=None — VAD-режим.
    Запись: пока ptt удержан или VAD в состоянии candidate/speech; сегмент режется по speech_end / release PTT / max_segment_sec.
    """

    def __init__(self, asr_fn=None, vad=None, base_dir=None, sample_rate=16000, min_segment_ms=300, max_segment_sec=30.0):
        self._base_dir = base_dir
        self._sample_rate = int(sample_rate)
        self._min_segment_ms = int(min_segment_ms)
        self._max_segment_sec = float(max_segment_sec)
        self._asr_fn = asr_fn or (lambda audio, language: _asr.transcribe(audio, language=language, local_only=True))
        self._vad = vad if vad is not None else _vad.make_vad(base_dir=base_dir)
        self._ptt = _vad.PushToTalk()
        self._lock = threading.RLock()
        self._mode = 'vad'
        self._recording = False
        self._buffer = bytearray()
        self._segments = 0
        self._last_transcript = None

    def _language(self):
        return str(_store.load_config(self._base_dir).get('language') or 'ru')[:8] or 'ru'

    def feed(self, chunk, ptt=None, transcribe=True):
        chunk = bytes(chunk or b'')
        with self._lock:
            events = []
            segment = None
            if ptt is not None:
                if bool(ptt):
                    self._mode = 'ptt'
                    self._ptt.press()
                    events.append({'type': 'ptt_on', 'ts': time.time()})
                    _obs.inc('voice.channel.ptt', state='on')
                else:
                    self._ptt.release()
                    events.append({'type': 'ptt_off', 'ts': time.time()})
                    _obs.inc('voice.channel.ptt', state='off')
            if chunk:
                _obs.inc('voice.channel.frames')
                events.extend(self._vad.feed(chunk))
            ptt_active = self._ptt.recording
            speech_start = any(e.get('type') == 'speech_start' for e in events)
            speech_end = any(e.get('type') == 'speech_end' for e in events)
            vad_speech = self._vad.state in ('candidate', 'speech')
            if not self._recording and (ptt_active or vad_speech or speech_start):
                self._recording = True
                self._buffer = bytearray()
            if self._recording and chunk:
                self._buffer.extend(chunk)
            if self._recording:
                stop = False
                if ptt is not None and not bool(ptt):
                    stop = True
                elif ptt is None and speech_end:
                    stop = True
                elif (len(self._buffer) / 2.0 / self._sample_rate) >= self._max_segment_sec:
                    stop = True
                    events.append({'type': 'segment_max', 'ts': time.time()})
                if stop:
                    segment = self._finalize(transcribe=transcribe, events=events)
            recording = self._recording
            _obs.gauge('voice.channel.recording', 1 if recording else 0)
            return {
                'recording': recording,
                'mode': self._mode,
                'vad_state': self._vad.state,
                'ptt': self._ptt.recording,
                'events': events,
                'segment': segment,
            }

    def _finalize(self, transcribe=True, events=None):
        pcm = bytes(self._buffer)
        self._buffer = bytearray()
        self._recording = False
        if self._mode == 'ptt':
            self._vad.reset()
        duration_sec = len(pcm) / 2.0 / self._sample_rate
        if duration_sec * 1000 < self._min_segment_ms:
            if events is not None:
                events.append({'type': 'segment_skipped', 'ts': time.time(), 'duration_sec': round(duration_sec, 3)})
            return None
        self._segments += 1
        idx = self._segments
        wav = pcm16_to_wav(pcm, self._sample_rate)
        dur = wav_duration_sec(wav, default=round(duration_sec, 3))
        t0 = time.perf_counter()
        asr_res = None
        transcript = None
        if transcribe:
            asr_res = self._asr_fn(wav, self._language()) or {}
            if asr_res.get('success'):
                transcript = str(asr_res.get('text') or '').strip() or None
        seg_ms = round((time.perf_counter() - t0) * 1000, 1)
        _obs.inc('voice.channel.segments')
        _obs.gauge('voice.channel.segment_ms', round(dur * 1000, 1))
        _obs.emit('voice.channel', 'segment finalized', index=idx, duration_sec=dur, mode=self._mode,
                  backend=(asr_res or {}).get('backend', 'none'), local_only=True, asr_ms=seg_ms)
        self._last_transcript = transcript
        _store.journal_append({'kind': 'channel', 'index': idx, 'mode': self._mode, 'duration_sec': dur,
                               'bytes': len(wav), 'backend': (asr_res or {}).get('backend', 'none'),
                               'local_only': True, 'text': transcript or ''}, base_dir=self._base_dir)
        if events is not None:
            events.append({'type': 'segment_done', 'ts': time.time(), 'index': idx, 'duration_sec': dur})
        return {
            'index': idx,
            'mode': self._mode,
            'duration_sec': dur,
            'bytes': len(wav),
            'transcript': transcript,
            'asr': ({k: asr_res.get(k) for k in ('success', 'code', 'tier', 'model', 'backend', 'confidence', 'elapsed_ms', 'error')}
                    if asr_res is not None else None),
        }

    def state(self):
        with self._lock:
            return {
                'recording': self._recording,
                'mode': self._mode,
                'vad_state': self._vad.state,
                'ptt': self._ptt.recording,
                'segments': self._segments,
                'buffered_bytes': len(self._buffer),
                'sample_rate': self._sample_rate,
                'local_only': True,
                'cloud': 'disabled in channel (R-081: аудио не покидает машину; cloud ASR — только opt-in R-037 вне канала)',
                'last_transcript': self._last_transcript,
            }

    def reset(self):
        with self._lock:
            self._buffer = bytearray()
            self._recording = False
            self._segments = 0
            self._last_transcript = None
            self._ptt.release()
            self._vad.reset()
            _obs.gauge('voice.channel.recording', 0)
            return self.state()


_CHANNEL = None
_CHANNEL_LOCK = threading.Lock()


def get_channel():
    global _CHANNEL
    with _CHANNEL_LOCK:
        if _CHANNEL is None:
            cfg = _store.load_config()
            vad_cfg = cfg.get('vad') or {}
            _CHANNEL = MicChannel(
                vad=_vad.make_vad(cfg=cfg),
                sample_rate=int(vad_cfg.get('sample_rate', 16000)),
                max_segment_sec=float((cfg.get('asr') or {}).get('max_audio_sec', 30)),
            )
        return _CHANNEL
