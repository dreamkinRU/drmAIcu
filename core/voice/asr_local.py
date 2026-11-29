# -*- coding: utf-8 -*-
"""core.voice.asr_local — R-107 (lane27 OFFLINE-VOICE, issue #157, §9.1): локальный ASR-провайдер `local:<tier>`.

faster-whisper (CTranslate2) из локального каталога data/voice/models/asr/<tier>/ (скачан через local_models,
без сети в рантайме); выбор модели (tier)/языка; VRAM-учёт: модель грузится по потребности и выгружается
(LRU-eviction при usage >= vram_evict_threshold, как в asr.py). Если локальной модели нет — код
local_model_missing, и канал (core/voice/asr.py, transcribe(provider='local:...')) fallback'ится на текущий
STT-провайдер (HF-tier/cloud по consent R-037). Модели — в data/voice/models/ (gitignored), скачивание —
POST /api/voice/local/download (huggingface_hub, опционально, с прогрессом).
Тяжёлый backend (faster_whisper) — lazy import; в тестах — backend_factory. stdlib-only на import.
Метрики OBS-01: counters voice.asr.local.runs (tier) + voice.asr.runs (tier, backend=local), gauges
voice.asr.local.last_ms / voice.asr.last_ms; события voice.asr_local; journal kind 'asr' backend 'local:<tier>'.
"""
import gc
import os
import tempfile
import threading
import time
from collections import OrderedDict

from core import obs as _obs
from . import asr as _asr
from . import local_models as _lm
from . import store as _store

PROVIDER_PREFIX = _lm.LOCAL_PROVIDER_PREFIX


class LocalModelMissing(Exception):
    """Локальная модель не установлена (скачать: POST /api/voice/local/download)."""

    def __init__(self, kind, ref, detail=''):
        super().__init__('local model missing: %s/%s %s' % (kind, ref, detail))
        self.kind = kind
        self.ref = ref
        self.detail = detail


def parse_provider(provider):
    """'local:medium' → 'medium'; 'local:' → '' (автовыбор tier); None/чужой префикс → None."""
    p = str(provider or '')
    if not p.startswith(PROVIDER_PREFIX):
        return None
    return p[len(PROVIDER_PREFIX):]


def installed_tiers(base_dir=None):
    """Установленные локально ASR-tiers (data/voice/models/asr/<tier>/model.bin), в порядке TIER_ORDER."""
    return [t for t in _asr.TIER_ORDER if _lm.is_installed('asr', t, base_dir)]


def pick_local_tier(preferred=None, base_dir=None, resources=None, cfg=None, duration_sec=None):
    """VRAM-aware выбор среди УСТАНОВЛЕННЫХ tier; None, если ни одной локальной модели нет.

    usage >= vram_evict_threshold → самый маленький installed; иначе preferred (или самый большой подходящий
    по free VRAM); длинное audio (> long_audio_sec) → large, если установлен и влезает."""
    installed = installed_tiers(base_dir)
    if not installed:
        return None
    cfg = cfg or _store.load_config(base_dir)
    asr_cfg = cfg.get('asr') or {}
    threshold = float(asr_cfg.get('vram_evict_threshold', 0.85))
    usage = _asr.vram_usage(resources)
    if usage is not None and usage >= threshold:
        return min(installed, key=lambda t: _asr.TIER_ORDER.index(t))
    free = _asr._free_vram_gb(resources)
    fits = [t for t in installed if free is None or float(_asr.TIERS[t]['vram_gb']) <= free]
    if not fits:
        fits = [min(installed, key=lambda t: _asr.TIER_ORDER.index(t))]
    if duration_sec is not None and duration_sec > float(asr_cfg.get('long_audio_sec', 8)) and 'large' in fits:
        return 'large'
    pref = preferred or asr_cfg.get('preferred_tier')
    if pref in fits:
        return pref
    return max(fits, key=lambda t: _asr.TIER_ORDER.index(t))


class LocalWhisperBackend:
    """faster-whisper из локального каталога data/voice/models/asr/<tier>/ (без сети); VRAM/CPU по наличию CUDA."""

    def __init__(self, tier, base_dir=None, use_cuda=None):
        if tier not in _asr.TIERS:
            raise ValueError('unknown asr tier: %r' % (tier,))
        if not _lm.is_installed('asr', tier, base_dir):
            raise LocalModelMissing('asr', tier, '(скачать: POST /api/voice/local/download {kind: asr, id: %s})' % tier)
        self.tier = tier
        self.model_name = _asr.TIERS[tier]['model']
        self.model_path = _lm.local_path('asr', tier, base_dir)
        from faster_whisper import WhisperModel  # lazy
        cuda = _asr.vram_usage() is not None if use_cuda is None else bool(use_cuda)
        self.use_cuda = cuda
        self._model = WhisperModel(self.model_path, device='cuda' if cuda else 'cpu',
                                   compute_type='float16' if cuda else 'int8')

    def transcribe(self, audio_bytes, language='ru'):
        t0 = time.perf_counter()
        with tempfile.NamedTemporaryFile(suffix='.wav', delete=True) as tf:
            tf.write(audio_bytes)
            tf.flush()
            segments, info = self._model.transcribe(tf.name, language=language or None, beam_size=1)
            text_parts = []
            logprobs = []
            for seg in segments:
                text_parts.append(seg.text or '')
                if getattr(seg, 'avg_logprob', None) is not None:
                    logprobs.append(float(seg.avg_logprob))
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        text = ' '.join(p.strip() for p in text_parts).strip()
        confidence = None
        if logprobs:
            import math
            confidence = round(math.exp(sum(logprobs) / len(logprobs)), 4)
        return {'text': text, 'confidence': confidence, 'elapsed_ms': elapsed_ms,
                'language': getattr(info, 'language', language)}

    def unload(self):
        self._model = None
        gc.collect()


class LocalASRManager:
    """R-107: LRU-кэш локальных backend'ов по tier, eviction при VRAM >= threshold (как asr.ASRManager)."""

    def __init__(self, backend_factory=None, base_dir=None, resources_fn=None, max_loaded=2):
        self._base_dir = base_dir
        self._backend_factory = backend_factory or (lambda tier: LocalWhisperBackend(tier, base_dir=base_dir))
        self._resources_fn = resources_fn or (lambda: _obs.sample_resources())
        self._max_loaded = int(max_loaded)
        self._loaded = OrderedDict()
        self._lock = threading.RLock()

    def _cfg(self):
        return _store.load_config(self._base_dir)

    def _maybe_evict(self, keep_tier=None):
        cfg = self._cfg().get('asr') or {}
        threshold = float(cfg.get('vram_evict_threshold', 0.85))
        usage = _asr.vram_usage(self._resources_fn())
        with self._lock:
            while len(self._loaded) > self._max_loaded:
                tier, backend = self._loaded.popitem(last=False)
                if tier != keep_tier:
                    try:
                        backend.unload()
                    except Exception:
                        pass
                else:
                    self._loaded[tier] = backend
                    self._loaded.move_to_end(tier)
                    break
            if usage is not None and usage >= threshold:
                for tier in list(self._loaded.keys()):
                    if tier == keep_tier:
                        continue
                    backend = self._loaded.pop(tier)
                    try:
                        backend.unload()
                    except Exception:
                        pass
                    _obs.emit('voice.asr_local', 'LRU eviction local asr backend (R-107)', level='warning',
                              tier=tier, vram_usage=round(usage, 3))

    def _get_backend(self, tier):
        with self._lock:
            self._maybe_evict(keep_tier=tier)
            backend = self._loaded.get(tier)
            if backend is not None:
                self._loaded.move_to_end(tier)
                return backend
            backend = self._backend_factory(tier)
            self._loaded[tier] = backend
            self._loaded.move_to_end(tier)
            _obs.emit('voice.asr_local', 'local asr backend loaded (R-107)', tier=tier,
                      model=_asr.TIERS[tier]['model'], path=os.path.relpath(_lm.local_path('asr', tier, self._base_dir),
                                                                            _store.VOICE_DIR if self._base_dir is None else self._base_dir))
            return backend

    def _missing(self, provider, requested):
        return {'success': False, 'code': 'local_model_missing', 'backend': 'local',
                'provider': str(provider) if provider else (PROVIDER_PREFIX + (requested or 'auto')),
                'tier': requested or None,
                'installed': installed_tiers(self._base_dir),
                'fallback': 'текущий STT-провайдер канала core/voice/asr.py (cloud — только opt-in R-037)',
                'error': 'локальная ASR-модель не установлена (скачать: POST /api/voice/local/download {kind: "asr", id: tier})'}

    def transcribe(self, audio_bytes, language='ru', provider=None, tier=None, duration_sec=None):
        """R-107: локальный ASR. provider='local:<tier>' (или tier=...); нет локальной модели → local_model_missing."""
        ref = parse_provider(provider) if provider is not None else None
        if provider is not None and ref is None:
            return {'success': False, 'code': 'unknown_provider', 'provider': str(provider),
                    'error': 'неизвестный ASR-провайдер %r (ожидается local:<tier>, tier: %s)' % (provider, list(_asr.TIERS))}
        requested = tier or ref
        if requested is not None and requested not in _asr.TIERS:
            return {'success': False, 'code': 'unknown_tier', 'tier': requested,
                    'error': 'неизвестный tier %r (есть: %s)' % (requested, list(_asr.TIERS))}
        cfg = self._cfg()
        if not audio_bytes:
            return {'success': False, 'code': 'empty_audio', 'error': 'пустой audio'}
        max_sec = float((cfg.get('asr') or {}).get('max_audio_sec', 30))
        if duration_sec is not None and duration_sec > max_sec:
            return {'success': False, 'code': 'audio_too_long', 'error': 'audio длиннее max_audio_sec=%s' % max_sec}
        chosen = requested if requested in _asr.TIERS else pick_local_tier(
            preferred=None, base_dir=self._base_dir, resources=self._resources_fn(), cfg=cfg, duration_sec=duration_sec)
        if chosen is None or not _lm.is_installed('asr', chosen, self._base_dir):
            return self._missing(provider, chosen or requested)
        try:
            backend = self._get_backend(chosen)
            t0 = time.perf_counter()
            raw = backend.transcribe(audio_bytes, language=language)
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
            text = str(raw.get('text') or '').strip()
            conf = raw.get('confidence')
            result = {'success': True, 'text': text, 'language': language, 'tier': chosen,
                      'model': _asr.TIERS[chosen]['model'], 'backend': 'local',
                      'provider': PROVIDER_PREFIX + chosen,
                      'model_path': os.path.relpath(_lm.local_path('asr', chosen, self._base_dir),
                                                    _store.VOICE_DIR if self._base_dir is None else self._base_dir),
                      'use_cuda': bool(getattr(backend, 'use_cuda', False)),
                      'confidence': conf, 'elapsed_ms': elapsed_ms}
            _obs.inc('voice.asr.local.runs', tier=chosen)
            _obs.inc('voice.asr.runs', tier=chosen, backend='local')
            _obs.gauge('voice.asr.local.last_ms', elapsed_ms)
            _obs.gauge('voice.asr.last_ms', elapsed_ms)
            _obs.emit('voice.asr_local', 'local asr (R-107)', tier=chosen, provider=PROVIDER_PREFIX + chosen,
                      chars=len(text), confidence=conf, elapsed_ms=elapsed_ms)
            _store.journal_append({'kind': 'asr', 'backend': 'local:' + chosen, 'provider': PROVIDER_PREFIX + chosen,
                                   'tier': chosen, 'language': language, 'text': text,
                                   'confidence': conf, 'elapsed_ms': elapsed_ms}, base_dir=self._base_dir)
            return result
        except LocalModelMissing as e:
            _obs.emit('voice.asr_local', 'local model missing (R-107)', level='warning', tier=chosen, detail=e.detail)
            return self._missing(provider, chosen)
        except Exception as e:
            _obs.emit('voice.asr_local', 'local asr failed (R-107)', level='error', tier=chosen, error=str(e)[:120])
            return {'success': False, 'code': 'local_asr_failed', 'backend': 'local',
                    'provider': PROVIDER_PREFIX + chosen, 'tier': chosen, 'model': _asr.TIERS[chosen]['model'],
                    'error': str(e)[:200],
                    'fallback': 'текущий STT-провайдер канала core/voice/asr.py (cloud — только opt-in R-037)'}


_MANAGERS = {}
_MANAGERS_LOCK = threading.Lock()


def get_manager(base_dir=None, resources_fn=None):
    """Singleton-менеджер на (base_dir); base_dir=None — продовый data/voice."""
    key = str(base_dir or '')
    with _MANAGERS_LOCK:
        m = _MANAGERS.get(key)
        if m is None:
            m = LocalASRManager(base_dir=base_dir, resources_fn=resources_fn)
            _MANAGERS[key] = m
        return m


def reset_managers():
    """Сброс singleton-ов (tests)."""
    with _MANAGERS_LOCK:
        _MANAGERS.clear()


def transcribe(audio_bytes, language='ru', provider=None, tier=None, duration_sec=None, base_dir=None):
    return get_manager(base_dir=base_dir).transcribe(audio_bytes, language=language, provider=provider,
                                                     tier=tier, duration_sec=duration_sec)
