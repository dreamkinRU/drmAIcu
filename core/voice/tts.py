# -*- coding: utf-8 -*-
"""core.voice.tts — R-035: локальный TTS (Piper primary, Kokoro fallback).

Выбор голоса из каталога data/voice/models.json, регулировка скорости (clamp min/max),
offline-realtime: синтез строго локально, без сети (playback без сети, journal «что сказано»).
p95 latency — rolling window, метрики OBS-01: voice.tts.runs (voice), gauges voice.tts.last_ms /
voice.tts.p95_ms. Piper/Kokoro — lazy import; в тестах — инъекция backend_factory.
R-108 (lane27, issue #157): провайдер 'local:piper' — см. core/voice/tts_local.py (голоса в data/voice/models/tts/).
"""
import base64
import threading
import time
from collections import deque

from core import obs as _obs
from . import store as _store


def percentile(values, p):
    vals = sorted(float(v) for v in values if v is not None)
    if not vals:
        return None
    k = (len(vals) - 1) * (p / 100.0)
    lo = int(k)
    hi = min(lo + 1, len(vals) - 1)
    frac = k - lo
    return round(vals[lo] + (vals[hi] - vals[lo]) * frac, 1)


def backend_available(name):
    if name == 'piper':
        try:
            import piper  # noqa: F401
            return {'available': True, 'detail': 'piper-tts установлен'}
        except Exception:
            try:
                import shutil
                if shutil.which('piper'):
                    return {'available': True, 'detail': 'piper CLI найден'}
            except Exception:
                pass
            return {'available': False, 'detail': 'piper не найден (pip piper-tts или piper CLI)'}
    if name == 'kokoro':
        try:
            import kokoro  # noqa: F401
            return {'available': True, 'detail': 'kokoro установлен'}
        except Exception as e:
            return {'available': False, 'detail': 'kokoro не установлен: %s' % str(e)[:120]}
    return {'available': False, 'detail': 'unknown backend'}


class PiperBackend:
    """Lazy piper: модель голоса из data/voice/models/tts/<file>."""

    def __init__(self, voice_file, base_dir=None):
        self.voice_file = voice_file
        self.sample_rate = 22050
        from piper import PiperVoice  # lazy
        self._voice = PiperVoice.load(voice_file)

    def synthesize(self, text, speed=1.0):
        import io
        buf = io.BytesIO()
        self._voice.synthesize(text, buf, length_scale=1.0 / float(speed or 1.0))
        return buf.getvalue()


class TTSEngine:
    """TTS engine: валидация голоса по каталогу, clamp скорости, метрики p95, journal."""

    def __init__(self, backend_factory=None, base_dir=None, latency_window=100):
        self._base_dir = base_dir
        self._backend_factory = backend_factory
        self._latencies = deque(maxlen=int(latency_window))
        self._lock = threading.RLock()

    def _cfg(self):
        return _store.load_config(self._base_dir)

    def list_voices(self):
        catalog = _store.load_catalog(self._base_dir)
        installed = {m.get('id'): m for m in _store.installed_models(self._base_dir) if m.get('kind') == 'tts'}
        voices = []
        for v in (catalog.get('tts') or {}).get('voices') or []:
            vid = v.get('id', '')
            entry = installed.get(vid) or {}
            voices.append({
                'id': vid,
                'language': v.get('language', ''),
                'quality': v.get('quality', ''),
                'url': v.get('url', ''),
                'installed': bool(entry.get('installed')),
                'bytes': int(entry.get('bytes') or 0),
            })
        return voices

    def _resolve_voice(self, voice):
        catalog = _store.load_catalog(self._base_dir)
        voices = (catalog.get('tts') or {}).get('voices') or []
        ids = [v.get('id', '') for v in voices]
        if voice and voice not in ids:
            raise ValueError('unknown_voice: %s (есть: %s)' % (voice, ', '.join(ids)))
        chosen = voice or ((self._cfg().get('tts') or {}).get('voice'))
        if chosen not in ids and ids:
            chosen = ids[0]
        info = next((v for v in voices if v.get('id') == chosen), {})
        return chosen, info

    def _make_backend(self, voice_id, info):
        if self._backend_factory is not None:
            return self._backend_factory(voice_id, info)
        base = self._base_dir or _store.VOICE_DIR
        import os
        voice_file = os.path.join(base, 'models', 'tts', info.get('file') or (voice_id + '.onnx'))
        if os.path.isfile(voice_file):
            return PiperBackend(voice_file, base_dir=self._base_dir)
        raise RuntimeError('tts voice model не найден: %s (см. data/voice/README.md — как скачать)' % voice_file)

    def status(self):
        """R-083: текущий TTS-статус — enabled/voice/speed + каталог голосов (installed-флаги)."""
        cfg = self._cfg()
        tts_cfg = cfg.get('tts') or {}
        return {
            'enabled': bool(tts_cfg.get('enabled', True)),
            'voice': tts_cfg.get('voice'),
            'speed': tts_cfg.get('speed', 1.0),
            'min_speed': tts_cfg.get('min_speed', 0.5),
            'max_speed': tts_cfg.get('max_speed', 2.0),
            'voices': self.list_voices(),
        }

    def synthesize(self, text, voice=None, speed=None, provider=None):
        """provider='local:piper' или voice='local:<voice-id>' (R-108, lane27): сначала локальный Piper из
        data/voice/models/tts/ (tts_local); при local_model_missing — fallback на текущий TTS-провайдер этого
        engine, в ответе provider_fallback='local_model_missing'. Облачный TTS — только opt-in (ADR-09)."""
        text = str(text or '').strip()
        if not text:
            return {'success': False, 'code': 'empty_text', 'error': 'пустой text'}
        if len(text) > 2000:
            return {'success': False, 'code': 'text_too_long', 'error': 'text длиннее 2000 символов'}
        cfg = self._cfg()
        tts_cfg = cfg.get('tts') or {}
        if not bool(tts_cfg.get('enabled', True)):
            return {'success': False, 'code': 'tts_disabled', 'error': 'TTS выключен (tts.enabled=false, R-083)'}
        provider_fallback = None
        if provider or (isinstance(voice, str) and voice.startswith('local:')):
            from . import tts_local as _tts_local
            raw_voice = voice if isinstance(voice, str) else None
            vid = raw_voice[len('local:'):] if raw_voice and raw_voice.startswith('local:') else None
            lres = _tts_local.get_manager(base_dir=self._base_dir).synthesize(
                text, voice=vid or None, speed=speed, provider=str(provider or 'local:piper'))
            if lres.get('success'):
                return lres
            if lres.get('code') == 'local_model_missing':
                provider_fallback = 'local_model_missing'
                voice = vid or None
            else:
                return lres
        try:
            voice_id, info = self._resolve_voice(voice)
        except ValueError as e:
            err = {'success': False, 'code': 'unknown_voice', 'error': str(e)}
            if provider_fallback is not None:
                err['provider_fallback'] = provider_fallback
            return err
        spd = float(speed if speed is not None else tts_cfg.get('speed', 1.0))
        spd = max(float(tts_cfg.get('min_speed', 0.5)), min(float(tts_cfg.get('max_speed', 2.0)), spd))
        t0 = time.perf_counter()
        try:
            backend = self._make_backend(voice_id, info)
            wav = backend.synthesize(text, spd)
        except Exception as e:
            _obs.emit('voice.tts', 'tts failed', level='error', voice=voice_id, error=str(e)[:120])
            err = {'success': False, 'code': 'tts_failed', 'error': str(e)[:200]}
            if provider_fallback is not None:
                err['provider_fallback'] = provider_fallback
                err['cloud_fallback'] = 'облачный TTS — только opt-in (ADR-09)'
            return err
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        with self._lock:
            self._latencies.append(elapsed_ms)
            p95 = percentile(list(self._latencies), 95)
        _obs.inc('voice.tts.runs', voice=voice_id)
        _obs.gauge('voice.tts.last_ms', elapsed_ms)
        if p95 is not None:
            _obs.gauge('voice.tts.p95_ms', p95)
        _obs.emit('voice.tts', 'tts synth', voice=voice_id, chars=len(text), elapsed_ms=elapsed_ms)
        _store.journal_append({'kind': 'tts', 'voice': voice_id, 'speed': spd, 'text': text,
                               'elapsed_ms': elapsed_ms, 'chars': len(text)}, base_dir=self._base_dir)
        out = {
            'success': True,
            'audio_b64': base64.b64encode(wav).decode('ascii'),
            'format': 'wav',
            'sample_rate': getattr(backend, 'sample_rate', 22050),
            'elapsed_ms': elapsed_ms,
            'voice': voice_id,
            'speed': spd,
            'chars': len(text),
        }
        if provider_fallback is not None:
            out['provider_fallback'] = provider_fallback
        return out


_ENGINE = None
_ENGINE_LOCK = threading.Lock()


def get_engine():
    global _ENGINE
    with _ENGINE_LOCK:
        if _ENGINE is None:
            _ENGINE = TTSEngine()
        return _ENGINE


def synthesize(text, voice=None, speed=None, provider=None):
    return get_engine().synthesize(text, voice=voice, speed=speed, provider=provider)


def status():
    return get_engine().status()
