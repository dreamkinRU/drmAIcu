# -*- coding: utf-8 -*-
"""core.mcp.domain — lane43 R-121 (issue #191): единый read-only доменный статус MCP-слоя.

Агрегирует McpClientManager (servers/tools/capabilities mapping) + OBS-01 метрики mcp.*
+ ресурсы RAM/VRAM. Без side-effects: не запускает серверы (в отличие от /api/mcp/overview).
Секреты не раскрывает: только безопасные поля list_servers/list_tools + счётчики.
"""
from datetime import datetime, timezone

from core import obs

DOMAIN = 'mcp'

# §10.1 ROADMAP_CONSOLIDATED: mcp_tool_call_latency_p50 150 → 100 → 60 ms (B→C→E)
TARGETS = {'mcp_tool_call_latency_p50_ms_max': 60}

_SAFE_SERVER_FIELDS = ('id', 'name', 'transport', 'enabled', 'state', 'tools_count')


def _ts_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _obs_prefix(prefix):
    snap = obs.snapshot_metrics()
    counters = {k: v for k, v in (snap.get('counters') or {}).items() if str(k).startswith(prefix)}
    gauges = {k: v for k, v in (snap.get('gauges') or {}).items() if str(k).startswith(prefix)}
    return {'counters': counters, 'gauges': gauges}


def mcp_domain_status(manager):
    """manager — core.mcp.client.McpClientManager. -> dict доменного статуса (read-only)."""
    servers_raw = manager.list_servers()
    servers = [{k: s.get(k) for k in _SAFE_SERVER_FIELDS} for s in servers_raw]
    tools = manager.list_tools()
    tools_total = len(tools)
    mapping = []
    for t in tools:
        sid = str(t.get('server') or t.get('sid') or '')
        name = str(t.get('name') or '')
        if sid and name:
            mapping.append({'capability': 'mcp.%s.%s' % (sid, name), 'server': sid, 'tool': name})
    metrics = {}
    try:
        metrics = manager.metrics() or {}
    except Exception:
        metrics = {}
    running = sum(1 for s in servers if s.get('state') == 'running')
    return {
        'domain': DOMAIN,
        'generated_at': _ts_now(),
        'servers': servers,
        'servers_total': len(servers),
        'servers_running': running,
        'tools_total': tools_total,
        'capabilities_mapping': mapping,
        'capabilities_registered': len(mapping),
        'metrics': metrics,
        'obs': _obs_prefix('mcp.'),
        'resources': obs.sample_resources(),
        'targets': TARGETS,
    }
