"""lane38 R-123 (OBS): алерты по метрикам — правила в data/obs/alerts.json, check против snapshot_metrics.

Read-only check; правила меняются через REST (origin-guard). Fail-closed: битый файл правил → [] (нет алертов).
Модуль stdlib-only на import (obs — lazy).
"""
import json
import os
import threading
import time

SCHEMA = 1
DEFAULT_RULES = {'schema': SCHEMA, 'rules': [], 'updated_at': None}
# rule: {'name', 'metric', 'op': 'gt'|'lt'|'ge'|'le', 'threshold', 'severity': 'info'|'warn'|'critical', 'enabled': True}

#: R-183 (ADR-16, issue #231) builtin-алерты: check_alerts применяет их всегда, помимо пользовательских
#: правил. Префикс-матч по ключам counters (key == prefix или key.startswith(prefix + ':')), т.к. счётчики
#: с labels хранятся как 'name:k=v' — алерт при исчерпании cloud free-tier и при исчерпании failover-цепочки.
BUILTIN_RULES = (
    {'name': 'cloud-free-tier-exhausted', 'metric_prefix': 'router.quota.hard_stop',
     'op': 'gt', 'threshold': 0, 'severity': 'critical'},
    {'name': 'failover-chain-exhausted', 'metric_prefix': 'router.failover.exhausted',
     'op': 'gt', 'threshold': 0, 'severity': 'critical'},
)

_lock = threading.RLock()
_cache = {'mtime': None, 'data': None}

_OPS = {
    'gt': lambda v, t: v > t,
    'lt': lambda v, t: v < t,
    'ge': lambda v, t: v >= t,
    'le': lambda v, t: v <= t,
}


def _base():
    return os.environ.get('DRMAICU_BASE') or os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))


def alerts_path(base=None):
    return os.path.join(base or _base(), 'data', 'obs', 'alerts.json')


def load_rules(base=None):
    path = alerts_path(base)
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return dict(DEFAULT_RULES)
    with _lock:
        if _cache['mtime'] != mt or _cache['data'] is None:
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    raw = json.load(f)
                if not isinstance(raw, dict) or raw.get('schema') != SCHEMA or not isinstance(raw.get('rules'), list):
                    _cache['data'] = dict(DEFAULT_RULES)
                else:
                    _cache['data'] = raw
            except Exception:
                _cache['data'] = dict(DEFAULT_RULES)
            _cache['mtime'] = mt
        return dict(_cache['data'])


def save_rules(rules, base=None):
    from guards import atomic_write_json
    if not isinstance(rules, list):
        return {'success': False, 'error': 'rules должен быть списком'}
    norm = []
    for r in rules:
        if not isinstance(r, dict) or not r.get('metric') or r.get('op') not in _OPS:
            return {'success': False, 'error': 'bad rule: %r' % (r,)}
        norm.append({'name': str(r.get('name') or r['metric']), 'metric': str(r['metric']), 'op': r['op'],
                     'threshold': float(r.get('threshold') or 0), 'severity': str(r.get('severity') or 'warn'),
                     'enabled': bool(r.get('enabled', True))})
    path = alerts_path(base)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = {'schema': SCHEMA, 'rules': norm, 'updated_at': time.time()}
    atomic_write_json(path, data)
    _cache['mtime'] = None
    return {'success': True, 'rules': norm}


def _builtin_active(counters):
    """R-183: builtin-алерты по префиксу счётчиков (cloud free-tier hard-stop, failover exhausted)."""
    active = []
    for r in BUILTIN_RULES:
        prefix = str(r.get('metric_prefix') or '')
        if not prefix:
            continue
        for key, value in (counters or {}).items():
            if key != prefix and not key.startswith(prefix + ':'):
                continue
            try:
                if _OPS[r['op']](float(value), float(r['threshold'])):
                    active.append({'name': r['name'], 'metric': key, 'op': r['op'],
                                   'threshold': r['threshold'], 'value': value,
                                   'severity': r.get('severity', 'warn'), 'builtin': True})
            except (TypeError, ValueError):
                continue
    return active


def check_alerts(base=None):
    """-> {'ok', 'active': [...], 'checked': n, 'at'}. Read-only. В active входят и R-183 builtin-алерты."""
    from core import obs
    rules = load_rules(base).get('rules') or []
    snap = obs.snapshot_metrics() or {}
    counters = (snap.get('counters') or {})
    gauges = (snap.get('gauges') or {})
    active = []
    for r in rules:
        if not r.get('enabled', True):
            continue
        metric = r['metric']
        value = counters.get(metric)
        if value is None:
            value = gauges.get(metric)
        if value is None:
            continue
        try:
            if _OPS[r['op']](float(value), float(r['threshold'])):
                active.append({'name': r['name'], 'metric': metric, 'op': r['op'],
                               'threshold': r['threshold'], 'value': value, 'severity': r.get('severity', 'warn')})
        except (TypeError, ValueError):
            continue
    active.extend(_builtin_active(counters))
    return {'ok': True, 'active': active, 'checked': len([r for r in rules if r.get('enabled', True)]),
            'at': time.time()}
