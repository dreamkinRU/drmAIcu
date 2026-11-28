# -*- coding: utf-8 -*-
"""core.router — Lane4 ROUTER Phase C (issue #108): LLM-ROUTER-01/02 — R-050, R-051 (ADR-12).

- R-050 / matrix.py: capability matrix «задача → модель» — lookup(task) ≤ 5 мс (in-memory),
  record_result — auto-update success-rate; local-first (cloud только при quota 429/lack of local),
  VRAM-fit, quotas. Кэш: data/router/matrix.json (envelope STORAGE_CONTRACT §8.1).
- R-051 / quota.py: cloud quota tracker per provider — free-tier лимиты (Groq 30k tok/h + 14.4k
  req/day и др.), hard-stop по daily cost cap, auto-refresh из rate-limit headers (ADR-16),
  без silent fallback на paid. State: data/router/quota.json (envelope). Секреты — только
  OS credential store (SEC-02), в файлах/логах их нет.

R-052/R-053 (failover chain, trigger 429-only) — отдельная lane4 FAILOVER (core/router/failover.py,
triggers.py), вне этого модуля. Модули stdlib-only на import.
"""
import os

from .matrix import (CapabilityMatrix, LOOKUP_BUDGET_MS, TASK_KINDS, configure, get_matrix,
                     lookup, probe_local_models, record_result, reset, set_matrix)
from .quota import (PROVIDER_LIMITS, QuotaExceeded, QuotaTracker, consume, get_quota_tracker,
                    remaining, set_quota_tracker)

__all__ = [
    'CapabilityMatrix', 'QuotaTracker', 'QuotaExceeded', 'PROVIDER_LIMITS',
    'TASK_KINDS', 'LOOKUP_BUDGET_MS',
    'get_matrix', 'set_matrix', 'configure', 'reset', 'lookup', 'record_result',
    'get_quota_tracker', 'set_quota_tracker', 'remaining', 'consume',
    'probe_local_models',
]

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROUTER_DIR = os.path.join(BASE, 'data', 'router')
MATRIX_PATH = os.path.join(ROUTER_DIR, 'matrix.json')
QUOTA_PATH = os.path.join(ROUTER_DIR, 'quota.json')
