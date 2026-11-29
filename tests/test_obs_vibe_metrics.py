# -*- coding: utf-8 -*-
"""Lane21 ROUTER-TASK (issue #146, §8.6): R-094 / VIBE-METRICS — метрики vibe-циклов поверх OBS-01.

- core/obs.py (аддитивно): vibe_metrics() — read-only читает core.vibe state (load_state, без записи):
  успех первой итерации, success rate, задержки run'ов (avg/last), tokens/cost, счётчики.
- snapshot_metrics() отдаёт ключ 'vibe' + gauges/counters vibe.*; REST GET /api/obs/metrics подхватывает
  (read-only, correlation ID из X-Correlation-ID); mutating на /api/obs/* — 403/405.
- fail-open: unknown schema_version state -> available=False + error (без падения).

Запуск: python -m pytest tests/test_obs_vibe_metrics.py -q
Без реальных LLM/loop вызовов.
"""
import json
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import core.obs as obs  # noqa: E402
import core.vibe as vibe  # noqa: E402
from guards import atomic_write_json, storage_envelope  # noqa: E402


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    obs.reset()
    monkeypatch.setattr(vibe, 'VIBE_DIR', str(tmp_path))
    vibe.reset_cache()
    yield tmp_path
    vibe.reset_cache()
    obs.reset()


def _write_state(base_dir, counters=None, runs=None):
    state = vibe.empty_state()
    state['counters'].update(counters or {})
    state['runs'].update(runs or {})
    err = vibe.save_state(state, base_dir=str(base_dir))
    assert err is None, err
    vibe.reset_cache()


# ---------------------------------------------------------------- unit: vibe_metrics

def test_vibe_metrics_empty_state_available_zeros(tmp_path):
    v = obs.vibe_metrics(base_dir=str(tmp_path))
    assert v['available'] is True and v['error'] == ''
    assert v['runs_total'] == 0 and v['first_iteration_success_rate'] is None
    assert v['avg_run_duration_sec'] is None and v['tokens_total'] == 0 and v['cost_usd_total'] == 0.0


def test_vibe_metrics_counters_rates_durations_cost(tmp_path):
    _write_state(tmp_path, counters={
        'runs_total': 4, 'runs_success': 3, 'first_iteration_success': 2,
        'escalations': 1, 'cancelled': 1, 'heal_retries': 2, 'applied': 1,
    }, runs={
        'r1': {'run_id': 'r1', 'created_at': '2026-11-29T10:00:00', 'finished_at': '2026-11-29T10:00:10',
               'tokens': 100, 'cost_usd': 0.001},
        'r2': {'run_id': 'r2', 'created_at': '2026-11-29T11:00:00', 'finished_at': '2026-11-29T11:00:30',
               'tokens': 300, 'cost_usd': 0.003},
        'r3': {'run_id': 'r3', 'created_at': '2026-11-29T12:00:00', 'finished_at': ''},  # без finished_at — без длительности
    })
    v = obs.vibe_metrics(base_dir=str(tmp_path))
    assert v['available'] is True
    assert v['runs_total'] == 4 and v['runs_success'] == 3 and v['applied'] == 1
    assert v['first_iteration_success_rate'] == 0.5
    assert v['success_rate'] == 0.75
    assert v['avg_run_duration_sec'] == 20.0 and v['last_run_duration_sec'] == 30.0
    assert v['tokens_total'] == 400 and v['cost_usd_total'] == 0.004
    assert v['escalations'] == 1 and v['cancelled'] == 1 and v['heal_retries'] == 2


def test_vibe_metrics_fail_open_on_unknown_schema(tmp_path):
    path = os.path.join(str(tmp_path), 'state.json')
    atomic_write_json(path, storage_envelope('core/vibe', {'runs': {}, 'counters': {}}, schema_version=99))
    vibe.reset_cache()
    v = obs.vibe_metrics(base_dir=str(tmp_path))
    assert v['available'] is False and 'UNKNOWN_SCHEMA' in v['error']
    raw = json.loads(open(path, encoding='utf-8').read())
    assert raw['schema_version'] == 99, 'fail closed: state не перезаписан'


# ---------------------------------------------------------------- snapshot_metrics -> 'vibe'

def test_snapshot_metrics_includes_vibe_and_gauges(tmp_path):
    _write_state(tmp_path, counters={'runs_total': 4, 'runs_success': 3, 'first_iteration_success': 2,
                                     'escalations': 1, 'cancelled': 0, 'heal_retries': 2, 'applied': 1},
                 runs={'r1': {'run_id': 'r1', 'created_at': '2026-11-29T10:00:00',
                              'finished_at': '2026-11-29T10:00:10', 'tokens': 100, 'cost_usd': 0.001}})
    snap = obs.snapshot_metrics()
    assert 'vibe' in snap and snap['vibe']['available'] is True
    assert snap['vibe']['first_iteration_success_rate'] == 0.5
    assert snap['gauges']['vibe.first_iteration_success_rate'] == 0.5
    assert snap['gauges']['vibe.success_rate'] == 0.75
    assert snap['gauges']['vibe.avg_run_duration_sec'] == 10.0
    assert snap['gauges']['vibe.tokens_total'] == 100 and snap['gauges']['vibe.cost_usd_total'] == 0.001
    assert snap['counters']['vibe.runs_total'] == 4
    assert snap['counters']['vibe.heal_retries'] == 2
    # старые ключи на месте (аддитивно)
    for k in ('uptime_sec', 'events', 'counters', 'gauges', 'runs_kept', 'runs_recent', 'resources'):
        assert k in snap


# ---------------------------------------------------------------- REST /api/obs/metrics

def test_obs_metrics_rest_includes_vibe_and_correlation(tmp_path):
    import importlib
    main = importlib.import_module('main')
    from fastapi.testclient import TestClient
    _write_state(tmp_path, counters={'runs_total': 2, 'runs_success': 1, 'first_iteration_success': 1},
                 runs={'r1': {'run_id': 'r1', 'created_at': '2026-11-29T10:00:00',
                              'finished_at': '2026-11-29T10:00:05', 'tokens': 10, 'cost_usd': 0.0001}})
    c = TestClient(main.app)
    r = c.get('/api/obs/metrics', headers={'X-Correlation-ID': 'lane21-req-1'})
    assert r.status_code == 200
    body = r.json()
    assert body['success'] is True and body['correlation_id'] == 'lane21-req-1'
    v = body['metrics']['vibe']
    assert v['available'] is True
    assert v['runs_total'] == 2 and v['first_iteration_success_rate'] == 0.5
    assert v['avg_run_duration_sec'] == 5.0 and v['tokens_total'] == 10
    assert body['metrics']['gauges']['vibe.first_iteration_success_rate'] == 0.5
    assert body['metrics']['counters']['vibe.runs_total'] == 2
    # self-событие эндпоинта с тем же correlation id
    evs = c.get('/api/obs/events', headers={'X-Correlation-ID': 'lane21-req-2'}).json()['events']
    assert any(e['kind'] == 'api.obs.metrics' and e['correlation_id'] == 'lane21-req-1' for e in evs)
    # read-only: mutating методы на /api/obs/* запрещены
    r = c.post('/api/obs/metrics', json={})
    assert r.status_code in (403, 405)
