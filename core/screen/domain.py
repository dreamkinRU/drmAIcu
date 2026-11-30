# -*- coding: utf-8 -*-
"""core.screen.domain — lane45 R-125 + R-135 (issue #192): единый read-only доменный статус computer-use.

Агрегирует capture/OCR/vision backends, активный VLM-tier, метаданные последнего screenshot
(без пикселей), счётчики automation/gate из OBS-01, метрику computer_use_success_rate,
ресурсы RAM/VRAM. Read-only: без новых OS-действий, CRITICAL-gate не ослабляется.
"""
from datetime import datetime, timezone

from core import obs
from core.screen import capture, ocr, vision
from core.screen import journal_read, load_config, redacted_config

DOMAIN = 'screen'

# §10.1 ROADMAP_CONSOLIDATED
TARGETS = {
    'computer_use_success_rate_min': 0.60,
    'vram_budget_utilization_max': 0.85,
}


def _ts_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _last_shot_meta():
    try:
        rows = journal_read(limit=50)
    except Exception:
        return None
    for row in rows:
        kind = str(row.get('kind') or '')
        if 'capture' in kind or 'shot' in kind:
            return {k: row.get(k) for k in ('ts', 'kind', 'backend', 'width', 'height', 'bytes', 'elapsed_ms') if k in row}
    return None


def screen_domain_status():
    """-> dict доменного статуса screen (read-only)."""
    snap = obs.snapshot_metrics()
    counters = {k: v for k, v in (snap.get('counters') or {}).items() if str(k).startswith('screen.')}
    gauges = {k: v for k, v in (snap.get('gauges') or {}).items() if str(k).startswith('screen.')}
    cfg = load_config()
    vcfg = cfg.get('vision') if isinstance(cfg, dict) else {}
    backends = dict(capture.backends_available())
    backends['tesseract'] = bool(ocr.engine_available('tesseract'))
    backends['paddleocr'] = bool(ocr.engine_available('paddleocr'))
    backends['ollama_vision_models'] = vision.ollama_models()
    return {
        'domain': DOMAIN,
        'generated_at': _ts_now(),
        'backends': backends,
        'config': redacted_config(cfg),
        'vision_tiers': vision.VISION_TIERS,
        'active_vision_tier': vision.pick_tier(preferred=(vcfg or {}).get('preferred_tier'), resources=snap.get('resources')),
        'last_shot': _last_shot_meta(),
        'obs': {'counters': counters, 'gauges': gauges},
        'computer_use_success_rate': gauges.get('screen.computer_use_success_rate'),
        'resources': snap.get('resources') or obs.sample_resources(),
        'targets': TARGETS,
    }
