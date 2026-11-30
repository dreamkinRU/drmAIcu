# -*- coding: utf-8 -*-
"""core.obs_summary — lane51 R-179 (issue #200, ROADMAP_CONSOLIDATED §9.4): единая read-only сводка
«этап / срок / результат» из obs-метрик (§10.1): snapshot_metrics (R-094 vibe), доменные статусы
(R-121..R-126: mcp/voice/screen/autonomy), алерты (R-123), quota (R-171 — только если смержен).

REST read-only `GET /api/obs/summary` в api/routes_system.py; UI-панель ObsSummaryPanel (PanelTab).

Security (R-140): read-only, без side-effects; deep-redaction результата (SEC-02: secret-like ключи
и token/password/bearer-паттерны → '***', как core.obs._redact_fields + api.shared.redact_text);
никаких путей/секретов пользователя в summary. Fail-closed (R-144): нет данных obs → пустые секции
со статусом UNAVAILABLE, HTTP 200, без падения. Метрика `obs.summary.rendered` — в роуте.

Модуль stdlib-only на import; доменные коллекторы и alerts — lazy-import (нет cycle: api → routes_system → core.obs).
"""
import importlib.util
from datetime import datetime, timezone

from core import obs

DOMAINS = ('mcp', 'voice', 'screen', 'autonomy')

STATUS_OK = 'OK'
STATUS_DEGRADED = 'DEGRADED'
STATUS_UNAVAILABLE = 'UNAVAILABLE'

_MAX_LIST = 20
_MAX_STR = 400

# target key (из domain TARGETS, вид `<metric>_max` / `<metric>_min`) → альтернативные имена метрик в obs gauges/counters
_ALIASES = {
    'voice_e2e_latency_p50_ms': ('voice.e2e_ms.p50',),
    'voice_e2e_latency_p95_ms': ('voice.e2e_ms.p95',),
    'mcp_tool_call_latency_p50_ms': ('mcp.tool_call_latency_p50_ms', 'mcp_tool_call_latency_p50'),
}


def _ts_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _redact_deep(value, depth=0):
    """SEC-02 deep-redaction: secret-like ключи → '***', строки → obs._redact; bounded (retention §10.1)."""
    if depth > 12:
        return '***'
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            key = str(k)
            out[key] = '***' if obs._SECRET_KEY_RE.search(key) else _redact_deep(v, depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        rows = [_redact_deep(v, depth + 1) for v in value[:_MAX_LIST]]
        if len(value) > _MAX_LIST:
            rows.append({'_truncated': len(value) - _MAX_LIST})
        return rows
    if isinstance(value, str):
        return obs._redact(value)[:_MAX_STR] if len(value) > _MAX_STR else obs._redact(value)
    return value


def _collect_mcp():
    try:
        from api.routes_mcp import get_mcp_manager
        manager = get_mcp_manager()
    except Exception:
        from core.mcp.client import McpClientManager
        manager = McpClientManager()
    from core.mcp.domain import mcp_domain_status
    return mcp_domain_status(manager)


def _collect_voice():
    from core.voice.domain import voice_domain_status
    return voice_domain_status()


def _collect_screen():
    from core.screen.domain import screen_domain_status
    return screen_domain_status()


def _collect_autonomy():
    from core.vibe.autonomy import autonomy_status
    return autonomy_status()


_COLLECTORS = {
    'mcp': _collect_mcp,
    'voice': _collect_voice,
    'screen': _collect_screen,
    'autonomy': _collect_autonomy,
}


def _lookup(metric, d, snap):
    """Значение метрики по target-имени: domain obs gauges/counters → snapshot → manager.metrics → aliases → спец-кейсы."""
    gauges = (d.get('obs') or {}).get('gauges') or {}
    counters = (d.get('obs') or {}).get('counters') or {}
    sgauges = (snap.get('gauges') or {})
    scounters = (snap.get('counters') or {})
    mgr = d.get('metrics') or {}
    cands = [metric, metric.replace('_', '.')]
    if metric.endswith('_ms'):
        base = metric[:-3]
        cands.append(base)
        cands.append(base.replace('_', '.'))
    for c in cands:
        for src in (gauges, sgauges, mgr, d, counters, scounters):
            if c in src:
                return src[c]
    for alias in _ALIASES.get(metric, ()):
        for src in (gauges, sgauges, mgr, d, counters, scounters):
            if alias in src:
                return src[alias]
    if metric.startswith('voice_e2e_latency_'):
        pct = metric.rsplit('_', 2)[-2]
        e2e = ((d.get('loop') or {}).get('e2e_latency_ms') or {})
        if pct in e2e:
            return e2e[pct]
    if metric == 'vram_budget_utilization':
        vram = (snap.get('resources') or {}).get('vram') or (d.get('resources') or {}).get('vram') or {}
        if vram.get('supported') and vram.get('total_gb'):
            return round(float(vram.get('used_gb') or 0) / float(vram['total_gb']), 4)
    return None


def _eval_targets(d, snap):
    """→ список {'metric','value','op','threshold','ok'} по domain TARGETS (§10.1 пороги). ok=None — нет данных."""
    out = []
    for key, thr in sorted((d.get('targets') or {}).items()):
        try:
            thr = float(thr)
        except (TypeError, ValueError):
            continue
        if key.endswith('_max'):
            metric, op = key[:-4], 'le'
        elif key.endswith('_min'):
            metric, op = key[:-4], 'ge'
        else:
            continue
        value = _lookup(metric, d, snap)
        ok = None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            ok = (float(value) <= thr) if op == 'le' else (float(value) >= thr)
        out.append({'metric': metric, 'value': value if isinstance(value, (int, float)) else None,
                    'op': op, 'threshold': thr, 'ok': ok})
    return out


def _domain_detail(name, d):
    """Компактный safe-поднабор domain-статуса для панели (полный dict — только в /api/*/domain/status)."""
    if name == 'mcp':
        return {'servers_total': d.get('servers_total'), 'servers_running': d.get('servers_running'),
                'tools_total': d.get('tools_total'), 'capabilities_registered': d.get('capabilities_registered'),
                'servers': d.get('servers') or []}
    if name == 'voice':
        return {'backends': d.get('backends'), 'loop': d.get('loop'), 'channel': d.get('channel'),
                'consent': d.get('consent')}
    if name == 'screen':
        return {'backends': d.get('backends'), 'active_vision_tier': d.get('active_vision_tier'),
                'computer_use_success_rate': d.get('computer_use_success_rate'), 'last_shot': d.get('last_shot')}
    if name == 'autonomy':
        auto = d.get('auto') or {}
        return {'auto': {k: auto.get(k) for k in ('cycles_total', 'active', 'max_cycles', 'checkpoints', 'metrics', 'statuses') if k in auto},
                'scenarios': d.get('scenarios'), 'pending_confirmations': len(d.get('pending_confirmations') or []),
                'security': d.get('security')}
    return {}


def _domain_section(name, snap):
    """→ {'domain','status','targets','metrics','detail','error'?}. Fail-closed: ошибка коллектора → UNAVAILABLE."""
    try:
        d = _COLLECTORS[name]()
        if not isinstance(d, dict):
            raise ValueError('collector returned %s' % type(d).__name__)
    except Exception as e:
        return {'domain': name, 'status': STATUS_UNAVAILABLE, 'targets': {}, 'metrics': [],
                'detail': {}, 'error': obs._redact('%s: %s' % (type(e).__name__, str(e)[:120]))}
    metrics = _eval_targets(d, snap)
    if any(m['ok'] is False for m in metrics):
        status = STATUS_DEGRADED
    else:
        status = STATUS_OK
    return {'domain': name, 'status': status, 'targets': d.get('targets') or {},
            'metrics': metrics, 'detail': _domain_detail(name, d)}


def _vibe_section():
    try:
        v = obs.vibe_metrics()
    except Exception as e:
        return {'status': STATUS_UNAVAILABLE, 'available': False,
                'error': obs._redact('%s: %s' % (type(e).__name__, str(e)[:120]))}
    out = dict(v)
    out['status'] = STATUS_OK if v.get('available') else STATUS_UNAVAILABLE
    return out


def _alerts_section():
    try:
        from core.alerts import check_alerts
        r = check_alerts() or {}
    except Exception as e:
        return {'status': STATUS_UNAVAILABLE, 'active': [], 'checked': 0,
                'error': obs._redact('%s: %s' % (type(e).__name__, str(e)[:120]))}
    active = list(r.get('active') or [])
    degraded = any(str(a.get('severity')) in ('warn', 'critical') for a in active)
    return {'status': STATUS_DEGRADED if degraded else STATUS_OK,
            'active': active, 'checked': r.get('checked', 0), 'at': r.get('at')}


def _quotas_section():
    """R-171 QUOTA-LEDGER: только если модуль смержен (сейчас отсутствует → ключ опускается, read-only)."""
    if importlib.util.find_spec('core.quota_ledger') is None:
        return None
    try:
        from core.quota_ledger import summary as ledger_summary
        return {'status': STATUS_OK, 'ledger': ledger_summary()}
    except Exception as e:
        return {'status': STATUS_UNAVAILABLE,
                'error': obs._redact('%s: %s' % (type(e).__name__, str(e)[:120]))}


def summary(base_dir=None):
    """R-179: единая read-only сводка → {'generated_at','status','domains','vibe','alerts','quotas'?}.

    fail-closed (R-144): snapshot_metrics упал → все секции UNAVAILABLE, без исключения.
    redaction (R-140/SEC-02): весь результат проходит _redact_deep."""
    try:
        snap = obs.snapshot_metrics()
        if not isinstance(snap, dict) or not snap:
            raise ValueError('empty snapshot')
        obs_ok = True
    except Exception:
        snap = {'counters': {}, 'gauges': {}, 'resources': {}}
        obs_ok = False
    domains = {}
    for name in DOMAINS:
        if obs_ok:
            domains[name] = _domain_section(name, snap)
        else:
            domains[name] = {'domain': name, 'status': STATUS_UNAVAILABLE, 'targets': {}, 'metrics': [],
                             'detail': {}, 'error': 'obs unavailable'}
    vibe = _vibe_section() if obs_ok else {'status': STATUS_UNAVAILABLE, 'available': False, 'error': 'obs unavailable'}
    alerts = _alerts_section() if obs_ok else {'status': STATUS_UNAVAILABLE, 'active': [], 'checked': 0,
                                                 'error': 'obs unavailable'}
    if obs_ok:
        status = STATUS_OK
        if any(d['status'] == STATUS_DEGRADED for d in domains.values()) or alerts['status'] == STATUS_DEGRADED:
            status = STATUS_DEGRADED
    else:
        status = STATUS_UNAVAILABLE
    out = {
        'generated_at': _ts_now(),
        'status': status,
        'domains': domains,
        'vibe': vibe,
        'alerts': alerts,
    }
    quotas = _quotas_section()
    if quotas is not None:
        out['quotas'] = quotas
    return _redact_deep(out)
