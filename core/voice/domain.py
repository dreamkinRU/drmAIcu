# -*- coding: utf-8 -*-
"""core.voice.domain — lane44 R-124 + R-134 (issue #190): единый read-only доменный статус voice.

Агрегирует backends (lazy-probe), loop state + e2e latency p50/p95, канал push-to-talk,
config (redacted), consent, OBS-01 voice.* метрики, ресурсы RAM/VRAM. Audio не логирует —
только метаданные (SEC-02). Read-only: ничего не запускает.
"""
from datetime import datetime, timezone

from core import obs
from core.voice import asr, tts, vad
from core.voice import store as vstore

DOMAIN = 'voice'

# §10.1 ROADMAP_CONSOLIDATED
TARGETS = {
    'voice_e2e_latency_p50_ms_max': 1500,
    'voice_e2e_latency_p95_ms_max': 4000,
    'asr_wer_max': 0.12,
}


def _ts_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _percentile(values, pct):
    vals = sorted(float(v) for v in values if isinstance(v, (int, float)))
    if not vals:
        return None
    k = max(0, min(len(vals) - 1, int(round((pct / 100.0) * (len(vals) - 1)))))
    return vals[k]


def _loop_state():
    from core.voice.loop import get_loop
    loop = get_loop()
    e2e = list(getattr(loop, '_e2e', []) or [])
    return {
        'e2e_samples': len(e2e),
        'e2e_latency_ms': {'p50': _percentile(e2e, 50), 'p95': _percentile(e2e, 95)},
        'barge_in_armed': bool(getattr(loop, '_barge', None) is not None and loop._barge.is_set() is False),
    }


def _channel_state():
    try:
        from core.voice.channel import get_channel
        st = get_channel().state() or {}
        out = {k: st.get(k) for k in ('active', 'session_id', 'asr_tier', 'wakeword', 'local_only') if k in st}
        out.setdefault('active', bool(st.get('active')))
        return out
    except Exception:
        return {'active': False, 'error': 'channel unavailable'}


def voice_domain_status():
    """-> dict доменного статуса voice (read-only; backends — lazy-probe как в /api/voice/status)."""
    snap = obs.snapshot_metrics()
    counters = {k: v for k, v in (snap.get('counters') or {}).items() if str(k).startswith('voice.')}
    gauges = {k: v for k, v in (snap.get('gauges') or {}).items() if str(k).startswith('voice.')}
    cfg = vstore.load_config()
    return {
        'domain': DOMAIN,
        'generated_at': _ts_now(),
        'backends': {
            'asr_faster_whisper': bool(asr.backend_available()),
            'tts_piper': bool(tts.backend_available('piper')),
            'tts_kokoro': bool(tts.backend_available('kokoro')),
            'wakeword_openwakeword': bool(vad.wakeword_available()),
        },
        'tiers': asr.TIERS,
        'config': vstore.redacted_config(cfg),
        'consent': vstore.get_consent(),
        'loop': _loop_state(),
        'channel': _channel_state(),
        'obs': {'counters': counters, 'gauges': gauges},
        'resources': snap.get('resources') or obs.sample_resources(),
        'targets': TARGETS,
    }
