# -*- coding: utf-8 -*-
"""core.vibe.autonomy — lane46 R-126 + R-136 + R-147 (issue #194): read-only статус автономии и безопасности.

R-126: реестр autonomous runs поверх core/vibe/auto.py (лимиты max_tasks/max_hours/max_tasks_per_hour,
kill-switch, journal) + OBS-01 auto_loop.*. R-136: сводка сценариев (циклы по mode).
R-147: политика READ/WRITE/CRITICAL + deny-by-default для unknown permissions + pending confirmations (redacted).
"""
from datetime import datetime, timezone

from core import obs
from core.vibe.auto import get_auto_loop

DOMAIN = 'autonomy'

# §10.1 ROADMAP_CONSOLIDATED: auto_loop_tasks_per_hour (Phase E)
TARGETS = {'auto_loop_tasks_per_hour_max': 20}


def _ts_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _security_policy():
    from core.plugins import permissions as P
    return {
        'levels': ['read', 'write', 'critical'],
        'policy_by_level': {'read': 'auto', 'write': 'confirm', 'critical': 'critical'},
        'unknown_permission_default_level': P.UNKNOWN_PERMISSION_DEFAULT_LEVEL,
        'critical_permissions': sorted(P.CRITICAL_PERMISSIONS),
    }


def _pending_confirmations():
    out = []
    try:
        from core.plugins.routes import get_manager
        m = get_manager()
        if m is not None:
            for it in m.pending_confirmations() or []:
                out.append({k: it.get(k) for k in ('id', 'plugin', 'capability', 'permission', 'policy', 'created', 'expires_in')})
    except Exception:
        out = []
    return out


def _scenarios(cycles):
    """R-136: сводка автономных сценариев по mode из cycles."""
    agg = {}
    for c in cycles:
        mode = str(c.get('mode') or 'default')
        row = agg.setdefault(mode, {'total': 0, 'last_status': None, 'last_ts': None})
        row['total'] += 1
        row['last_status'] = c.get('status')
        row['last_ts'] = c.get('started_ts') or c.get('finished_ts')
    return agg


def autonomy_status():
    """-> dict доменного статуса autonomy (read-only)."""
    auto = get_auto_loop()
    st = auto.status()
    cycles = auto.list_cycles(limit=50)
    snap = obs.snapshot_metrics()
    counters = {k: v for k, v in (snap.get('counters') or {}).items() if str(k).startswith('auto_loop.') or str(k).startswith('vibe.auto')}
    gauges = {k: v for k, v in (snap.get('gauges') or {}).items() if str(k).startswith('auto_loop.')}
    journal = []
    try:
        journal = auto.journal(limit=20)
    except Exception:
        journal = []
    return {
        'domain': DOMAIN,
        'generated_at': _ts_now(),
        'auto': st,
        'runs': cycles,
        'scenarios': _scenarios(cycles),
        'journal': journal,
        'security': _security_policy(),
        'pending_confirmations': _pending_confirmations(),
        'obs': {'counters': counters, 'gauges': gauges},
        'targets': TARGETS,
    }
