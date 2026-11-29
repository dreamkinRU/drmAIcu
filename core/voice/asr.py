# -*- coding: utf-8 -*-
"""core.voice.asr — R-033 hybrid ASR stack + R-037 cloud ASR fallback (opt-in).

Local-first, VRAM-aware: faster-whisper tiers small/medium/large; выбор tier по свободной VRAM;
LRU-eviction загруженных backend'ов при VRAM >= 85%; длинное аудио -> large-v3; низкая
confidence на medium -> повтор на large (hybrid). Cloud fallback — ТОЛЬКО при явном consent
(R-037, по умолчанию ВЫКЛ): validate_url (публичный URL, без loopback/private), ключ — из env/OS
credential store и никогда не логируется, transcript проходит redaction, запись в journal.
Метрики OBS-01: counters voice.asr.runs (tier/backend), gauges voice.asr.last_ms, события voice.asr.
R-107 (lane27, issue #157): провайдер 'local:<tier>' — см. core/voice/asr_local.py (модели в data/voice/models/).
Тяжёлый backend (faster_whisper) — lazy import; в тестах — инъекция backend_factory/cloud_client.
"""
import gc
import os
import tempfile
import threading
import time
from collections import OrderedDict

from core import obs as _obs
from . import store as _store

TIERS = {
    'small': {'model': 'Systran/faster-whisper-small', 'vram_gb': 1.0,
              'repo': 'https://huggingface.co/Systran/faster-whisper-small'},
    'medium': {'model': 'Systran/faster-whisper-medium', 'vram_gb': 2.5,
               'repo': 'https://huggingface.co/Systran/faster-whisper-medium'},
    'large': {'model': 'Systran/faster-whisper-large-v3', 'vram_gb': 6.0,
              'repo': 'https://huggingface.co/Systran/faster-whisper-large-v3'},
}
TIER_ORDER = ('small', 'medium', 'large')


def wer(reference, hypothesis):
    """Word Error Rate: (S+D+I)/N по словам; пустая reference -> 0.0 при пустой hypothesis, иначе 1.0."""
    ref = str(reference or '').split()
    hyp = str(hypothesis or '').split()
    if not ref:
        return 0.0 if not hyp else 1.0
    d = [[0] * (len(hyp) + 1) for _ in range(len(ref) + 1)]
    for i in range(len(ref) + 1):
        d[i][0] = i
    for j in range(len(hyp) + 1):
        d[0][j] = j
    for i in range(1, len(ref) + 1):
        for j in range(1, len(hyp) + 1):
            cost = 0 if ref[i - 1] == hyp[j - 1] else 1
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
    return d[-1][-1] / len(ref)


def vram_usage(resources=None):
    """Доля занятой VRAM 0..1 или None, если платформа не поддержана («unsupported != 0»)."""
    res = resources if resources is not None else _obs.sample_resources()
    v = (res or {}).get('vram') or {}
    if not v.get('supported') or not v.get('total_gb'):
        return None
    try:
        return float(v.get('used_gb') or 0) / float(v['total_gb'])
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _free_vram_gb(resources=None):
    res = resources if resources is not None else _obs.sample_resources()
    v = (res or {}).get('vram') or {}
    if not v.get('supported') or not v.get('total_gb'):
        return None
    try:
        return max(0.0, float(v['total_gb']) - float(v.get('used_gb') or 0))
    except (TypeError, ValueError):
        return None


def pick_tier(preferred=None, resources=None, cfg=None):
    """VRAM-aware выбор tier: при usage >= порога — small (eviction); иначе самый большой tier, что влезает в free VRAM."""
    cfg = cfg or _store.load_config()
    asr_cfg = cfg.get('asr') or {}
    threshold = float(asr_cfg.get('vram_evict_threshold', 0.85))
    usage = vram_usage(resources)
    if usage is not None and usage >= threshold:
        return 'small'
    free = _free_vram_gb(resources)
    if free is None:
        pref = preferred or asr_cfg.get('preferred_tier') or 'medium'
        return pref if pref in TIERS else 'medium'
    best = 'small'
    for tier in TIER_ORDER:
        if float(TIERS[tier]['vram_gb']) <= free:
            best = tier
    pref = preferred or asr_cfg.get('preferred_tier')
    if pref in TIERS and float(TIERS[pref]['vram_gb']) <= free and TIER_ORDER.index(pref) > TIER_ORDER.index(best):
        return pref
    return best


def _cloud_url_ok(url):
    """R-037 SSRF-gate для cloud ASR endpoint: validate_url (link-local/metadata/reserved) + запрет loopback/private IP-литералов."""
    from guards import validate_url
    ok, why = validate_url(url)
    if not ok:
        return False, why
    import ipaddress
    from urllib.parse import urlparse
    host = (urlparse(str(url)).hostname or '').lower()
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True, ''
    if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return False, 'cloud ASR endpoint не может быть локальным/приватным адресом: %s' % ip
    return True, ''


def backend_available():
    try:
        import faster_whisper  # noqa: F401
        return {'available': True, 'detail': 'faster-whisper %s' % getattr(faster_whisper, '__version__', '?')}
    except Exception as e:
        return {'available': False, 'detail': 'faster-whisper не установлен: %s' % str(e)[:120]}


class FasterWhisperBackend:
    """Lazy faster-whisper backend одного tier. Модель грузится в __init__ (тяжёлый import — внутри)."""

    def __init__(self, tier):
        if tier not in TIERS:
            raise ValueError('unknown asr tier: %r' % (tier,))
        self.tier = tier
        self.model_name = TIERS[tier]['model']
        from faster_whisper import WhisperModel  # lazy
        use_cuda = vram_usage() is not None
        self._model = WhisperModel(
            self.model_name,
            device='cuda' if use_cuda else 'cpu',
            compute_type='float16' if use_cuda else 'int8',
        )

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


class ASRManager:
    """Hybrid ASR: LRU-кэш backend'ов по tier, eviction при VRAM >= threshold, hybrid retry на large, cloud fallback по consent."""

    def __init__(self, backend_factory=None, cloud_client=None, base_dir=None, resources_fn=None):
        self._base_dir = base_dir
        self._backend_factory = backend_factory or (lambda tier: FasterWhisperBackend(tier))
        self._cloud_client = cloud_client
        self._resources_fn = resources_fn or (lambda: _obs.sample_resources())
        self._loaded = OrderedDict()
        self._lock = threading.RLock()

    def _cfg(self):
        return _store.load_config(self._base_dir)

    def _maybe_evict(self, keep_tier=None):
        cfg = self._cfg().get('asr') or {}
        threshold = float(cfg.get('vram_evict_threshold', 0.85))
        max_loaded = int(cfg.get('max_loaded_models', 2))
        usage = vram_usage(self._resources_fn())
        with self._lock:
            while len(self._loaded) > max_loaded:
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
                    _obs.emit('voice.asr.evict', 'LRU eviction asr backend', level='warning',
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
            _obs.emit('voice.asr.load', 'asr backend loaded', tier=tier, model=TIERS[tier]['model'])
            return backend

    def _cloud_fallback(self, audio_bytes, language, cfg, consent, reason):
        """R-037: ТОЛЬКО при явном consent. URL — validate_url (публичный), ключ — env/OS store, redaction, journal, counter."""
        if not (consent or {}).get('enabled'):
            return {'success': False, 'code': 'cloud_consent_required',
                    'error': 'cloud ASR fallback отключён: требуется явное согласие (POST /api/voice/cloud-consent)'}
        cloud_cfg = cfg.get('cloud_asr') or {}
        url = str(cloud_cfg.get('url') or '').strip()
        if not url:
            return {'success': False, 'code': 'cloud_url_missing', 'error': 'cloud_asr.url не задан в конфиге'}
        ok, why = _cloud_url_ok(url)
        if not ok:
            return {'success': False, 'code': 'cloud_url_rejected', 'error': 'URL отклонён: %s' % why}
        client = self._cloud_client
        if client is None:
            def client(u, audio, lang, timeout, key):
                import requests
                r = requests.post(u, files={'file': ('audio.wav', audio, 'audio/wav')},
                                  data={'language': lang or ''}, timeout=timeout,
                                  headers={'Authorization': 'Bearer ' + (key or '')} if key else {})
                r.raise_for_status()
                return r.json()
        api_key = os.environ.get('DRMAICU_CLOUD_ASR_KEY', '')
        t0 = time.perf_counter()
        try:
            data = client(url, audio_bytes, language, float(cloud_cfg.get('timeout_sec', 30)), api_key)
        except Exception as e:
            _obs.emit('voice.asr.cloud', 'cloud ASR failed', level='error', reason=reason, error=str(e)[:120])
            return {'success': False, 'code': 'cloud_asr_failed', 'error': str(e)[:200]}
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        text = str((data or {}).get('text') or '')
        _obs.inc('voice.asr.cloud')
        _obs.inc('voice.asr.runs', tier='cloud', backend='cloud')
        _obs.gauge('voice.asr.last_ms', elapsed_ms)
        _obs.emit('voice.asr.cloud', 'cloud ASR used (opt-in)', level='warning', reason=reason,
                  chars=len(text), elapsed_ms=elapsed_ms)
        _store.journal_append({'kind': 'asr', 'backend': 'cloud', 'reason': reason,
                               'language': language, 'chars': len(text),
                               'elapsed_ms': elapsed_ms, 'consent_note': (consent or {}).get('note', '')},
                              base_dir=self._base_dir)
        return {'success': True, 'text': text, 'language': language, 'tier': 'cloud',
                'model': str(cloud_cfg.get('provider') or 'cloud'), 'backend': 'cloud',
                'confidence': (data or {}).get('confidence'), 'elapsed_ms': elapsed_ms, 'retries': 1}

    def transcribe(self, audio_bytes, language='ru', tier=None, duration_sec=None, consent=None, local_only=False,
                   provider=None):
        """local_only=True (R-081 микрофонный канал): при ошибке локального ASR НЕ обращаться к cloud fallback —
        аудио не покидает машину; вернуть local_asr_failed. Cloud — только явный opt-in вне канала (R-037).
        provider='local:<tier>' (R-107, lane27): сначала локальная модель из data/voice/models/asr/ (asr_local);
        при local_model_missing — fallback на текущий STT-провайдер этого manager, в ответе provider_fallback."""
        cfg = self._cfg()
        asr_cfg = cfg.get('asr') or {}
        if not audio_bytes:
            return {'success': False, 'code': 'empty_audio', 'error': 'пустой audio'}
        max_sec = float(asr_cfg.get('max_audio_sec', 30))
        if duration_sec is not None and duration_sec > max_sec:
            return {'success': False, 'code': 'audio_too_long', 'error': 'audio длиннее max_audio_sec=%s' % max_sec}
        consent = consent if consent is not None else _store.get_consent(self._base_dir)
        provider_fallback = None
        if provider:
            from . import asr_local as _asr_local
            if _asr_local.parse_provider(provider) is None:
                return {'success': False, 'code': 'unknown_provider', 'provider': str(provider),
                        'error': 'неизвестный ASR-провайдер %r (ожидается local:<tier>, tier: %s)' % (provider, list(TIERS))}
            lres = _asr_local.get_manager(base_dir=self._base_dir, resources_fn=self._resources_fn).transcribe(
                audio_bytes, language=language, provider=provider, duration_sec=duration_sec)
            if lres.get('success'):
                return lres
            if lres.get('code') != 'local_model_missing':
                return lres
            provider_fallback = 'local_model_missing'
        chosen = tier if tier in TIERS else pick_tier(tier, resources=self._resources_fn(), cfg=cfg)
        long_audio = duration_sec is not None and duration_sec > float(asr_cfg.get('long_audio_sec', 8))
        if long_audio and chosen != 'large':
            free = _free_vram_gb(self._resources_fn())
            if free is None or free >= float(TIERS['large']['vram_gb']):
                chosen = 'large'
        hybrid_conf = float(asr_cfg.get('hybrid_confidence', 0.6))
        retries = 0
        last_error = None
        while True:
            try:
                backend = self._get_backend(chosen)
                t0 = time.perf_counter()
                raw = backend.transcribe(audio_bytes, language=language)
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
                text = str(raw.get('text') or '').strip()
                conf = raw.get('confidence')
                result = {'success': True, 'text': text, 'language': language, 'tier': chosen,
                          'model': TIERS[chosen]['model'], 'backend': 'local',
                          'confidence': conf, 'elapsed_ms': elapsed_ms, 'retries': retries}
                _obs.inc('voice.asr.runs', tier=chosen, backend='local')
                _obs.gauge('voice.asr.last_ms', elapsed_ms)
                _obs.emit('voice.asr', 'asr local', tier=chosen, chars=len(text),
                          confidence=conf, elapsed_ms=elapsed_ms)
                if (conf is not None and conf < hybrid_conf and chosen != 'large' and retries == 0):
                    free = _free_vram_gb(self._resources_fn())
                    if free is None or free >= float(TIERS['large']['vram_gb']):
                        retries += 1
                        chosen = 'large'
                        continue
                _store.journal_append({'kind': 'asr', 'backend': 'local', 'tier': chosen,
                                       'language': language, 'text': text,
                                       'confidence': conf, 'elapsed_ms': elapsed_ms},
                                      base_dir=self._base_dir)
                if provider_fallback is not None:
                    result['provider_fallback'] = provider_fallback
                return result
            except Exception as e:
                last_error = e
                _obs.emit('voice.asr', 'asr local failed', level='error', tier=chosen, error=str(e)[:120])
                break
        if local_only:
            _obs.emit('voice.asr', 'asr local-only: cloud fallback отключён (R-081)', level='warning',
                      tier=chosen, error=str(last_error)[:120])
            res = {'success': False, 'code': 'local_asr_failed', 'backend': 'local', 'local_only': True,
                   'tier': chosen, 'model': TIERS[chosen]['model'],
                   'error': 'локальный ASR недоступен, cloud fallback запрещён (local_only): %s' % str(last_error)[:200]}
            if provider_fallback is not None:
                res['provider_fallback'] = provider_fallback
            return res
        cf = self._cloud_fallback(audio_bytes, language, cfg, consent, reason='local_error: %s' % str(last_error)[:120])
        if provider_fallback is not None:
            cf['provider_fallback'] = provider_fallback
        return cf


_MANAGER = None
_MANAGER_LOCK = threading.Lock()


def get_manager():
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is None:
            _MANAGER = ASRManager()
        return _MANAGER


def transcribe(audio_bytes, language='ru', tier=None, duration_sec=None, consent=None, local_only=False, provider=None):
    return get_manager().transcribe(audio_bytes, language=language, tier=tier,
                                    duration_sec=duration_sec, consent=consent, local_only=local_only, provider=provider)
