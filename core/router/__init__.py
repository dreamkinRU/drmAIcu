# -*- coding: utf-8 -*-
"""core.router — роутер моделей drmAIcu (Phase C, §5.2 ROADMAP_CONSOLIDATED).

Lane4 ROUTER (issue #108, R-050/R-051): matrix.py (capability matrix, lookup(task) <= 5 мс, record_result) + quota.py (cloud quota tracker, remaining/consume).
Lane4 FAILOVER (issue #109, R-052/R-053): failover.py / triggers.py — failover-цепочка local -> cloud free -> cloud paid, триггер только quota 429 (ADR-12), circuit breaker cooldown 60 с / max_hops 3.
Lane21 ROUTER-TASK (issue #146, R-093): matrix.simulate(task) — read-only роутинг по типу задачи (chat/vision/code/stt/tts/screen) + reason trace; matrix.task_kinds().

Только runtime-хранилища в data/router/** (см. data/router/README.md).
"""
import os

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROUTER_DIR = os.path.join(BASE, 'data', 'router')
CONFIG_PATH = os.path.join(ROUTER_DIR, 'config.json')
CONSENT_PATH = os.path.join(ROUTER_DIR, 'consent.json')
JOURNAL_PATH = os.path.join(ROUTER_DIR, 'journal.jsonl')
CATALOG_PATH = os.path.join(ROUTER_DIR, 'providers.json')
KEYS_DIR = os.path.join(ROUTER_DIR, 'keys')

from .matrix import (CapabilityMatrix, LOOKUP_BUDGET_MS, TASK_KINDS, configure, get_matrix,
                     lookup, probe_local_models, record_result, reset, set_matrix, simulate, task_kinds)
from .quota import (PROVIDER_LIMITS, QuotaExceeded, QuotaTracker, consume, get_quota_tracker,
                    remaining, set_quota_tracker)

try:
    from .failover import FailoverChain, get_chain, reset_chain
    from .triggers import is_quota_429, should_switch
    _FAILOVER = True
except Exception:
    _FAILOVER = False

__all__ = [
    'CapabilityMatrix', 'QuotaTracker', 'QuotaExceeded', 'PROVIDER_LIMITS',
    'TASK_KINDS', 'LOOKUP_BUDGET_MS',
    'get_matrix', 'set_matrix', 'configure', 'reset', 'lookup', 'record_result', 'simulate', 'task_kinds',
    'get_quota_tracker', 'set_quota_tracker', 'remaining', 'consume',
    'probe_local_models',
]
