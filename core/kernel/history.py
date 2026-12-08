# -*- coding: utf-8 -*-
"""5.2: история запусков (метрики TTFT/elapsed/tps + provenance) — выделено из agent_engine."""
from typing import Dict, Optional


def build_run_entry(mode: str, provider, model, elapsed, ttft, tokens, tps, provenance: Optional[dict] = None) -> Dict:
    """Единая форма записи о запуске (бывшее тело AgentEngine._record_run)."""
    return {
        'mode': str(mode or 'task'),
        'provider': str(provider or ''),
        'model': str(model or ''),
        'elapsed_sec': round(float(elapsed or 0), 2),
        'ttft_sec': round(float(ttft if ttft is not None else (elapsed or 0)), 2),
        'tokens': int(tokens or 0),
        'tps': round(float(tps or 0), 1),
        'provenance': provenance or {},
    }
