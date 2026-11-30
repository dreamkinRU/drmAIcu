# -*- coding: utf-8 -*-
"""lane51 R-179 (issue #200, ROADMAP_CONSOLIDATED §9.4): OBS-DASHBOARD — единая read-only сводка
«этап/срок/результат»: core/obs_summary.summary() + REST GET /api/obs/summary (api/routes_system.py).

- структура ответа {domains: {mcp,voice,screen,autonomy}, vibe, alerts, quotas?}, статусы OK/DEGRADED/UNAVAILABLE;
- redaction (SEC-02): secret-like ключи/значения → '***', в JSON ответа секрета нет;
- 200 без внешних зависимостей (коллекторы fail-closed → UNAVAILABLE, не падает);
- DEGRADED по алерту (R-123 правила) и по нарушению порога домена (§10.1 targets);
- fail-closed: нет данных obs → пустые секции UNAVAILABLE, HTTP 200;
- read-only: mutating на /api/obs/summary — 403/405; self-event api.obs.summary + counter obs.summary.rendered.

Запуск: python -m pytest tests/test_lane51_obs_summary.py -q
Без реальных LLM/MCP/voice-вызовов (коллекторы подменяются или работают fail-closed).
"""
import json
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import core.obs as obs  # noqa: E402
import core.obs_summary as obs_summary  # noqa: E402
import core.vibe as vibe  # noqa: E402
from core import alerts as alerts_mod  # noqa: E402

STATUSES = {'OK', 'DEGRADED', 'UNAVAILABLE'}


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    obs.reset()
    monkeypatch.setattr(alerts_mod, '_base', lambda: str(tmp_path))
    monkeypatch.setattr(vibe, 'VIBE_DIR', str(tmp_path))
    vibe.reset_cache()
    alerts_mod._cache['mtime'] = None
    alerts_mod._cache['data'] = None
    yield tmp_path
    vibe.reset_cache()
    obs.reset()
    alerts_mod._cache['mtime'] = None
    alerts_mod._cache['data'] = None


def _canned(name):
    base = {'domain': name, 'generated_at': '2026-12-01T00:00:00.000Z', 'obs': {'counters': {}, 'gauges': {}},
            'targets': {}, 'resources': {}}
    if name == 'mcp':
        base.update({'targets': {'mcp_tool_call_latency_p50_ms_max': 60}, 'metrics': {},
                     'servers_total': 1, 'servers_running': 0, 'tools_total': 2, 'capabilities_registered': 2,
                     'servers': [{'id': 'demo', 'state': 'stopped'}]})
    elif name == 'voice':
        base.update({'targets': {'voice_e2e_latency_p50_ms_max': 1500, 'voice_e2e_latency_p95_ms_max': 4000,
                                 'asr_wer_max': 0.12},
                     'backends': {'asr_faster_whisper': False}, 'loop': {'e2e_latency_ms': {'p50': 700, 'p95': 1200}},
                     'channel': {'active': False}, 'consent': {'voice': True}})
    elif name == 'screen':
        base.update({'targets': {'computer_use_success_rate_min': 0.60, 'vram_budget_utilization_max': 0.85},
                     'backends': {'mss': True}, 'active_vision_tier': 'local',
                     'computer_use_success_rate': 0.8, 'last_shot': {'ts': '2026-12-01T00:00:00Z'}})
    elif name == 'autonomy':
        base.update({'targets': {'auto_loop_tasks_per_hour_max': 20},
                     'auto': {'cycles_total': 1, 'active': [], 'metrics': {'auto_loop_tasks_per_hour': 2}},
                     'scenarios': {'default': {'total': 1}}, 'pending_confirmations': [], 'security': {'levels': ['read']}})
    return base


@pytest.fixture
def _canned_collectors(monkeypatch):
    for name in obs_summary.DOMAINS:
        monkeypatch.setitem(obs_summary._COLLECTORS, name, (lambda n=name: _canned(n)))


# ---------------------------------------------------------------- unit: структура

def test_summary_structure_statuses_ok(_canned_collectors):
    s = obs_summary.summary()
    assert s['status'] in STATUSES
    assert set(s['domains'].keys()) == set(obs_summary.DOMAINS)
    for name, d in s['domains'].items():
        assert d['domain'] == name and d['status'] in STATUSES
        assert isinstance(d['metrics'], list) and isinstance(d['targets'], dict) and isinstance(d['detail'], dict)
    assert 'vibe' in s and s['vibe']['status'] in STATUSES
    assert 'alerts' in s and s['alerts']['status'] in STATUSES and isinstance(s['alerts']['active'], list)
    assert 'generated_at' in s
    # R-171 пока не смержен → quotas отсутствует
    assert 'quotas' not in s
    # домены в норме (пороги не нарушены) → OK
    assert s['status'] == 'OK'
    assert all(d['status'] == 'OK' for d in s['domains'].values())


def test_summary_domain_metric_rows_and_targets(_canned_collectors):
    s = obs_summary.summary()
    voice = s['domains']['voice']
    by_metric = {m['metric']: m for m in voice['metrics']}
    # voice e2e p50 из loop.e2e_latency_ms (700 ≤ 1500 → ok)
    assert by_metric['voice_e2e_latency_p50_ms']['value'] == 700
    assert by_metric['voice_e2e_latency_p50_ms']['ok'] is True
    assert by_metric['voice_e2e_latency_p50_ms']['op'] == 'le'
    assert by_metric['voice_e2e_latency_p50_ms']['threshold'] == 1500
    # asr_wer нет данных → ok None (не падает, не DEGRADED)
    assert by_metric['asr_wer']['value'] is None and by_metric['asr_wer']['ok'] is None
    screen = s['domains']['screen']
    scr = {m['metric']: m for m in screen['metrics']}
    assert scr['computer_use_success_rate']['value'] == 0.8 and scr['computer_use_success_rate']['ok'] is True
    assert scr['computer_use_success_rate']['op'] == 'ge'


def test_summary_domain_degraded_on_target_breach(_canned_collectors):
    obs.gauge('auto_loop_tasks_per_hour', 25)  # autonomy target max 20
    s = obs_summary.summary()
    auto = s['domains']['autonomy']
    assert auto['status'] == 'DEGRADED'
    m = [m for m in auto['metrics'] if m['metric'] == 'auto_loop_tasks_per_hour'][0]
    assert m['value'] == 25 and m['ok'] is False
    assert s['status'] == 'DEGRADED'


def test_summary_collector_error_is_unavailable_not_crash(monkeypatch):
    def boom():
        raise RuntimeError('collector down')
    monkeypatch.setitem(obs_summary._COLLECTORS, 'voice', boom)
    for name in ('mcp', 'screen', 'autonomy'):
        monkeypatch.setitem(obs_summary._COLLECTORS, name, (lambda n=name: _canned(n)))
    s = obs_summary.summary()
    assert s['domains']['voice']['status'] == 'UNAVAILABLE'
    assert 'error' in s['domains']['voice']
    assert s['domains']['mcp']['status'] == 'OK'
    assert s['status'] == 'OK'  # один UNAVAILABLE домен не роняет общий статус в DEGRADED


# ---------------------------------------------------------------- unit: redaction

def test_summary_redaction_secrets_masked(_canned_collectors, monkeypatch):
    def leaky():
        d = _canned('voice')
        d['detail_probe'] = {'api_key': 'sk-live-12345', 'note': 'token=abcsecret', 'nested': {'password': 'hunter2'}}
        d['config'] = {'authorization': 'Bearer xyz789', 'plain': 'ok'}
        return d
    monkeypatch.setitem(obs_summary._COLLECTORS, 'voice', leaky)
    s = obs_summary.summary()
    raw = json.dumps(s, ensure_ascii=False)
    for secret in ('sk-live-12345', 'abcsecret', 'hunter2', 'xyz789'):
        assert secret not in raw
    assert '***' in raw


# ---------------------------------------------------------------- unit: fail-closed

def test_summary_fail_closed_without_obs(monkeypatch):
    def boom():
        raise RuntimeError('no obs')
    monkeypatch.setattr(obs, 'snapshot_metrics', boom)
    monkeypatch.setattr(obs_summary.obs, 'snapshot_metrics', boom)
    s = obs_summary.summary()
    assert s['status'] == 'UNAVAILABLE'
    for d in s['domains'].values():
        assert d['status'] == 'UNAVAILABLE' and d['metrics'] == []
    assert s['vibe']['status'] == 'UNAVAILABLE'
    assert s['alerts']['status'] == 'UNAVAILABLE'


# ---------------------------------------------------------------- unit: alerts → DEGRADED

def test_summary_alerts_degraded(tmp_path, _canned_collectors):
    r = alerts_mod.save_rules([{'name': 'test-breach', 'metric': 'obs.test.gauge', 'op': 'gt', 'threshold': 10,
                                'severity': 'critical', 'enabled': True}])
    assert r['success']
    obs.gauge('obs.test.gauge', 99)
    s = obs_summary.summary()
    assert s['alerts']['status'] == 'DEGRADED'
    assert len(s['alerts']['active']) == 1 and s['alerts']['active'][0]['name'] == 'test-breach'
    assert s['status'] == 'DEGRADED'


# ---------------------------------------------------------------- REST /api/obs/summary

def test_rest_summary_200_structure_readonly_and_self_metric():
    import importlib
    main = importlib.import_module('main')
    from fastapi.testclient import TestClient
    c = TestClient(main.app)
    r = c.get('/api/obs/summary', headers={'X-Correlation-ID': 'lane51-req-1'})
    assert r.status_code == 200
    body = r.json()
    assert body['success'] is True and body['correlation_id'] == 'lane51-req-1'
    assert body['status'] in STATUSES
    assert set(body['domains'].keys()) == {'mcp', 'voice', 'screen', 'autonomy'}
    for d in body['domains'].values():
        assert d['status'] in STATUSES
        assert isinstance(d['metrics'], list) and isinstance(d['detail'], dict)
    assert body['vibe']['status'] in STATUSES
    assert body['alerts']['status'] in STATUSES and isinstance(body['alerts']['active'], list)
    # self-event + counter obs.summary.rendered (R-143)
    evs = c.get('/api/obs/events', headers={'X-Correlation-ID': 'lane51-req-2'}).json()['events']
    assert any(e['kind'] == 'api.obs.summary' and e['correlation_id'] == 'lane51-req-1' for e in evs)
    m = c.get('/api/obs/metrics').json()['metrics']
    assert m['counters'].get('obs.summary.rendered', 0) >= 1
    # read-only: mutating методы на /api/obs/summary запрещены
    r = c.post('/api/obs/summary', json={})
    assert r.status_code in (403, 405)


def test_rest_summary_degraded_on_alert(tmp_path):
    import importlib
    main = importlib.import_module('main')
    from fastapi.testclient import TestClient
    r = alerts_mod.save_rules([{'name': 'rest-breach', 'metric': 'obs.rest.gauge', 'op': 'gt', 'threshold': 1,
                                'severity': 'warn', 'enabled': True}])
    assert r['success']
    obs.gauge('obs.rest.gauge', 5)
    c = TestClient(main.app)
    r = c.get('/api/obs/summary')
    assert r.status_code == 200
    body = r.json()
    assert body['alerts']['status'] == 'DEGRADED'
    assert any(a['name'] == 'rest-breach' for a in body['alerts']['active'])
    assert body['status'] == 'DEGRADED'
    raw = json.dumps(body, ensure_ascii=False)
    assert 'obs.rest.gauge' in raw  # метрики видны, секреты — нет
