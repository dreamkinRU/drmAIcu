# -*- coding: utf-8 -*-
"""core.voice.tts_local — R-108 (lane27 OFFLINE-VOICE, issue #157, §9.1): локальный TTS-провайдер `local:piper`.

Piper из data/voice/models/tts/<voice>.onnx (+ .onnx.json; скачан через local_models, без сети в рантайме);
выбор голоса из каталога data/voice/models.json; регулировка скорости (clamp min/max как в tts.py);
VRAM/CPU-режим (use_cuda = VRAM доступна → onnxruntime CUDA provider, иначе CPU). Fallback на облачный TTS —
ТОЛЬКО opt-in (ADR-09): при отсутствии локального голоса — код local_model_missing, канал (core/voice/tts.py,
synthesize(provider='local:piper')) fallback'ится на текущий TTS-провайдер. Piper — lazy import; в тестах — backend_factory.
Метрики OBS-01: counters voice.tts.local.runs (voice) + voice.tts.runs (voice), gauges voice.tts.local.last_ms /
voice.tts.local.p95_ms + voice.tts.last_ms / voice.tts.p95_ms; события voice.tts_local; journal kind 'tts' backend 'local:piper'.
"""
import base64
import threading
import time
from collections import OrderedDict, deque

from core import obs as _obs
from . import asr as _asr
from . import local_models as _lm
from . import store as _store
from .tts import percentile as _percentile

PROVIDER_PREFIX = _lm.LOCAL_PROVIDER_PREFIX
DEFAULT_PROVIDER = 'local:piper'
MAX_TEXT_CHARS = 2000


class LocalModelMissing(Exception):
    """Локальный голос не установлен (скачать: POST /api/voice/local/download)."""

    def __init__(self, kind, ref, detail=''):
        super().__init__('local model missing: %s/%s %s' % (kind, ref, detail))
        self.kind = kind
        self.ref = ref
        self.detail = detail


def parse_provider(provider):
    """'local:piper' → 'piper'; 'local:<voice-id>' → '<voice-id>'; 'local:' → ''; None/чужой → None."""
    p = str(provider or '')
    if not p.startswith(PROVIDER_PREFIX):
        return None
    return p[len(PROVIDER_PREFIX):]


def installed_voices(base_dir=None):
    """Установленные локально голоса Piper (data/voice/models/tts/<file>.onnx)."""
    return [e['id'] for e in _lm.catalog_entries('tts', base_dir) if _lm.is_installed('tts', e['id'], base_dir)]


def cuda_available(resources=None):
    """VRAM доступна → CUDA-режим (onnxruntime CUDAExecutionProvider); unsupported != 0 (OBS-01)."""
    return _asr.vram_usage(resources) is not None


class LocalPiperBackend:
    """Piper из локального файла data/voice/models/tts/<voice>.onnx; use_cuda по наличию VRAM."""

    def __init__(self, voice_id, base_dir=None, use_cuda=None):
        if not _lm.is_installed('tts', voice_id, base_dir):
            raise LocalModelMissing('tts', voice_id,
                                    '(скачать: POST /api/voice/local/download {kind: tts, id: %s})' % voice_id)
        self.voice_id = voice_id
        self.voice_file = _lm.local_path('tts', voice_id, base_dir)
        from piper import PiperVoice  # lazy
        cuda = cuda_available() if use_cuda is None else bool(use_cuda)
        self.use_cuda = cuda
        self._voice = PiperVoice.load(self.voice_file, use_cuda=cuda)
        voice_cfg = getattr(self._voice, 'config', None)
        try:
            self.sample_rate = int(getattr(voice_cfg, 'sample_rate', 22050) or 22050)
        except (TypeError, ValueError):
            self.sample_rate = 22050

    def synthesize(self, text, speed=1.0):
        import io
        buf = io.BytesIO()
        self._voice.synthesize(text, buf, length_scale=1.0 / float(speed or 1.0))
        return buf.getvalue()

    def unload(self):
        self._voice = None


class LocalTTSManager:
    """R-108: LRU-кэш локальных голосов (max_loaded), выбор голоса, clamp скорости, VRAM/CPU, метрики/journal."""

    def __init__(self, backend_factory=None, base_dir=None, resources_fn=None, max_loaded=3, latency_window=100):
        self._base_dir = base_dir
        self._backend_factory = backend_factory or (lambda voice_id: LocalPiperBackend(voice_id, base_dir=base_dir))
        self._resources_fn = resources_fn or (lambda: _obs.sample_resources())
        self._max_loaded = int(max_loaded)
        self._latencies = deque(maxlen=int(latency_window))
        self._loaded = OrderedDict()
        self._lock = threading.RLock()

    def _cfg(self):
        return _store.load_config(self._base_dir)

    def list_voices(self):
        """Каталог голосов + installed/bytes (read-only)."""
        installed = set(installed_voices(self._base_dir))
        rows = []
        for e in _lm.catalog_entries('tts', self._base_dir):
            try:
                path = _lm.local_path('tts', e['id'], self._base_dir)
                size = _lm.path_size(path) if e['id'] in installed else 0
            except _lm.LocalModelError:
                size = 0
            rows.append({'id': e['id'], 'language': e.get('language', ''), 'quality': e.get('quality', ''),
                         'url': e.get('url', ''), 'installed': e['id'] in installed, 'bytes': size})
        return rows

    def _resolve_voice(self, voice):
        ids = [e['id'] for e in _lm.catalog_entries('tts', self._base_dir)]
        if voice and voice not in ids:
            raise ValueError('unknown_voice: %s (есть: %s)' % (voice, ', '.join(ids)))
        chosen = voice or ((self._cfg().get('tts') or {}).get('voice'))
        if chosen not in ids and ids:
            chosen = ids[0]
        return chosen

    def _get_backend(self, voice_id):
        with self._lock:
            while len(self._loaded) >= self._max_loaded:
                _vid, backend = self._loaded.popitem(last=False)
                try:
                    backend.unload()
                except Exception:
                    pass
            backend = self._loaded.get(voice_id)
            if backend is not None:
                self._loaded.move_to_end(voice_id)
                return backend
            backend = self._backend_factory(voice_id)
            self._loaded[voice_id] = backend
            self._loaded.move_to_end(voice_id)
            _obs.emit('voice.tts_local', 'local piper voice loaded (R-108)', voice=voice_id,
                      use_cuda=bool(getattr(backend, 'use_cuda', False)))
            return backend

    def _missing(self, voice_id):
        return {'success': False, 'code': 'local_model_missing', 'backend': DEFAULT_PROVIDER, 'voice': voice_id,
                'installed': installed_voices(self._base_dir),
                'cloud_fallback': 'облачный TTS — только opt-in (ADR-09); локально: POST /api/voice/local/download {kind: "tts", id: voice}',
                'error': 'локальный голос не установлен: %s' % voice_id}

    def synthesize(self, text, voice=None, speed=None, provider=None):
        """R-108: локальный Piper TTS. provider='local:piper' (или voice='local:<voice-id>'); нет модели → local_model_missing."""
        ref = parse_provider(provider) if provider is not None else None
        if provider is not None and ref is None:
            return {'success': False, 'code': 'unknown_provider', 'provider': str(provider),
                    'error': 'неизвестный TTS-провайдер %r (ожидается local:piper или local:<voice-id>)' % (provider,)}
        text = str(text or '').strip()
        if not text:
            return {'success': False, 'code': 'empty_text', 'error': 'пустой text'}
        if len(text) > MAX_TEXT_CHARS:
            return {'success': False, 'code': 'text_too_long', 'error': 'text длиннее %d символов' % MAX_TEXT_CHARS}
        cfg = self._cfg()
        tts_cfg = cfg.get('tts') or {}
        if not bool(tts_cfg.get('enabled', True)):
            return {'success': False, 'code': 'tts_disabled', 'error': 'TTS выключен (tts.enabled=false, R-083)'}
        vid = voice
        if isinstance(voice, str) and voice.startswith(PROVIDER_PREFIX):
            vid = voice[len(PROVIDER_PREFIX):] or None
        if ref and ref != 'piper':
            vid = vid or ref
        try:
            chosen = self._resolve_voice(vid)
        except ValueError as e:
            return {'success': False, 'code': 'unknown_voice', 'error': str(e)}
        if not _lm.is_installed('tts', chosen, self._base_dir):
            return self._missing(chosen)
        spd = float(speed if speed is not None else tts_cfg.get('speed', 1.0))
        spd = max(float(tts_cfg.get('min_speed', 0.5)), min(float(tts_cfg.get('max_speed', 2.0)), spd))
        try:
            backend = self._get_backend(chosen)
            t0 = time.perf_counter()
            wav = backend.synthesize(text, spd)
        except LocalModelMissing:
            return self._missing(chosen)
        except Exception as e:
            _obs.emit('voice.tts_local', 'local tts failed (R-108)', level='error', voice=chosen, error=str(e)[:120])
            return {'success': False, 'code': 'tts_failed', 'backend': DEFAULT_PROVIDER, 'voice': chosen,
                    'error': str(e)[:200], 'cloud_fallback': 'облачный TTS — только opt-in (ADR-09)'}
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        with self._lock:
            self._latencies.append(elapsed_ms)
            p95 = _percentile(list(self._latencies), 95)
        _obs.inc('voice.tts.local.runs', voice=chosen)
        _obs.inc('voice.tts.runs', voice=chosen)
        _obs.gauge('voice.tts.local.last_ms', elapsed_ms)
        _obs.gauge('voice.tts.last_ms', elapsed_ms)
        if p95 is not None:
            _obs.gauge('voice.tts.local.p95_ms', p95)
            _obs.gauge('voice.tts.p95_ms', p95)
        _obs.emit('voice.tts_local', 'local tts synth (R-108)', voice=chosen, chars=len(text),
                  elapsed_ms=elapsed_ms, use_cuda=bool(getattr(backend, 'use_cuda', False)))
        _store.journal_append({'kind': 'tts', 'backend': DEFAULT_PROVIDER, 'provider': DEFAULT_PROVIDER,
                               'voice': chosen, 'speed': spd, 'text': text,
                               'elapsed_ms': elapsed_ms, 'chars': len(text)}, base_dir=self._base_dir)
        return {'success': True, 'audio_b64': base64.b64encode(wav).decode('ascii'), 'format': 'wav',
                'sample_rate': int(getattr(backend, 'sample_rate', 22050)),
                'voice': chosen, 'speed': spd, 'backend': DEFAULT_PROVIDER,
                'provider': str(provider) if provider else DEFAULT_PROVIDER,
                'use_cuda': bool(getattr(backend, 'use_cuda', False)),
                'elapsed_ms': elapsed_ms, 'chars': len(text)}


_MANAGERS = {}
_MANAGERS_LOCK = threading.Lock()


def get_manager(base_dir=None, resources_fn=None):
    """Singleton-менеджер на (base_dir); base_dir=None — продовый data/voice."""
    key = str(base_dir or '')
    with _MANAGERS_LOCK:
        m = _MANAGERS.get(key)
        if m is None:
            m = LocalTTSManager(base_dir=base_dir, resources_fn=resources_fn)
            _MANAGERS[key] = m
        return m


def reset_managers():
    """Сброс singleton-ов (tests)."""
    with _MANAGERS_LOCK:
        _MANAGERS.clear()


def synthesize(text, voice=None, speed=None, provider=None, base_dir=None):
    return get_manager(base_dir=base_dir).synthesize(text, voice=voice, speed=speed, provider=provider)
