# -*- coding: utf-8 -*-
"""core.screen.domain — lane45 R-125 + R-135 (issue #192): единый read-only доменный статус computer-use.

Агрегирует capture/OCR/vision backends, активный VLM-tier, метаданные последнего screenshot
(без пикселей), счётчики automation/gate из OBS-01, метрику computer_use_success_rate,
ресурсы RAM/VRAM. Read-only: без новых OS-действий, CRITICAL-gate не ослабляется.

lane55 SCREEN-STAB (issue #204, R-176): + VLM-tier выбор local-first (cloud — только opt-in
через vision.allow_cloud), + блок computer_use (success_rate + цель, bench-отчёт, uia_first_share),
+ цели/пороги bench в TARGETS (R-141: success_rate на fake-наборе >= 0.80).
"""
from datetime import datetime, timezone

from core import obs
from core.screen import bench as _bench
from core.screen import capture, ocr, uia_actions, vision
from core.screen import journal_read, load_config, redacted_config

DOMAIN = 'screen'

# §10.1 ROADMAP_CONSOLIDATED + lane55 R-176 (bench-пороги из core/screen/bench.py)
TARGETS = {
    'computer_use_success_rate_min': 0.60,
    'vram_budget_utilization_max': 0.85,
}
TARGETS.update(_bench.BENCH_TARGETS)


def _ts_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _first_not_none(*vals):
    for v in vals:
        if v is not None:
            return v
    return None


def select_vlm_tier(cfg=None, resources=None, local_models=None):
    """
    R-176: выбор VLM-tier — local first, cloud ТОЛЬКО при opt-in (vision.allow_cloud=true)
    и отсутствии локальных vision-моделей в Ollama. -> {'tier', 'source': 'local'|'cloud',
    'local_first': True, 'cloud_opt_in', 'local_available', 'local_models'}.
    """
    cfg = cfg if isinstance(cfg, dict) else load_config()
    vcfg = cfg.get('vision') or {}
    cloud_opt_in = bool(vcfg.get('allow_cloud', False))
    models = local_models if local_models is not None else vision.ollama_models()
    local_available = bool(models)
    tier = vision.pick_tier(preferred=vcfg.get('preferred_tier'), resources=resources, cfg=cfg)
    if not local_available and cloud_opt_in:
        chosen, source = 'cloud', 'cloud'
    else:
        chosen, source = tier, 'local'
    return {
        'local_first': True,
        'cloud_opt_in': cloud_opt_in,
        'local_available': local_available,
        'local_models': [str(m) for m in models][:20],
        'tier': chosen,
        'source': source,
    }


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
    share = _first_not_none(gauges.get('screen.uia_first_share'), uia_actions.uia_first_share(snap))
    success_rate = _first_not_none(gauges.get('screen.computer_use_success_rate'),
                                   gauges.get('screen.computer_use.success_rate'))
    return {
        'domain': DOMAIN,
        'generated_at': _ts_now(),
        'backends': backends,
        'config': redacted_config(cfg),
        'vision_tiers': vision.VISION_TIERS,
        'active_vision_tier': vision.pick_tier(preferred=(vcfg or {}).get('preferred_tier'), resources=snap.get('resources')),
        'vlm_tier_selection': select_vlm_tier(cfg=cfg, resources=snap.get('resources')),
        'last_shot': _last_shot_meta(),
        'obs': {'counters': counters, 'gauges': gauges},
        'computer_use_success_rate': success_rate,
        'computer_use': {
            'success_rate': success_rate,
            'success_rate_target_min': TARGETS['computer_use_success_rate_min'],
            'bench': _bench.bench_status(),
            'bench_success_rate_target_min': TARGETS['computer_use_bench_success_rate_min'],
            'uia_first_share': share,
            'uia_first_share_min': TARGETS['uia_first_share_min'],
        },
        'uia_first_share': share,
        'resources': snap.get('resources') or obs.sample_resources(),
        'targets': TARGETS,
    }
