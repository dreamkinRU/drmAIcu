# -*- coding: utf-8 -*-
"""OBS-01 (R-024): core/obs.py — структурированные события (correlation IDs, retention,
redaction через api.shared.redact_text) и метрики (RAM/VRAM, «unsupported ≠ 0»),
read-only эндпоинты /api/obs/events и /api/obs/metrics в api/routes_system.py."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import obs


@pytest.fixture(autouse=True)
def _reset_store():
    obs.reset()
    obs.bind_correlation_id('')  # contextvar переживает obs.reset() — иначе leak между файлами шарда
    yield
    obs.reset()
    obs.bind_correlation_id('')


def test_emit_and_query_filters():
    obs.emit('llm.run', 'run ok', level='info', correlation_id='cid-1', provider='ollama')
    obs.emit('api.obs.events', 'read', level='info', correlation_id='cid-2')
    obs.emit('plugins.self_check', 'bad', level='warn', correlation_id='cid-1')
    rows = obs.query(limit=100)
    assert len(rows) == 3
    assert rows[0]['seq'] == 1 and rows[0]['kind'] == 'llm.run'
    assert rows[0]['correlation_id'] == 'cid-1'
    assert [r['kind'] for r in obs.query(kind='llm.run')] == ['llm.run']
    assert len(obs.query(correlation_id='cid-1')) == 2
    assert [r['level'] for r in obs.query(level='warn')] == ['warn']
    assert len(obs.query(search='self_check')) == 1
    assert obs.query(limit=2)[-1]['seq'] == 3


def test_redaction_via_api_shared_redact_text():
    ev = obs.emit('test.secret', 'key=abc123 password=hunter2',
                  api_key='sk-live-123', token='tok-999',
                  url='https://user:pass@example.com/x?access_token=abc')
    assert 'sk-live-123' not in ev['message'] and '***' in ev['message']
    blob = str(ev['fields'])
    assert 'sk-live-123' not in blob and 'tok-999' not in blob and 'hunter2' not in blob
    assert 'user:pass' not in blob and 'access_token=***' in blob
    row = obs.query(kind='test.secret')[0]
    assert '***' in row['message']


def test_retention_max_events():
    store = obs.ObsStore(max_events=5)
    for i in range(10):
        store.emit('t', 'm%d' % i)
    rows = store.query(limit=100)
    assert len(rows) == 5
    assert rows[0]['message'] == 'm5' and rows[-1]['message'] == 'm9'


def test_retention_max_age_prunes():
    store = obs.ObsStore(max_events=100, max_age_sec=-1)
    store.emit('t', 'old')
    store.emit('t', 'new')
    assert store.query(limit=100) == []


def test_correlation_ids():
    obs.bind_correlation_id('')  # сброс: в шарде мог остаться cid от другого теста (issue #378)
    assert obs.current_correlation_id() == ''
    obs.bind_correlation_id('abc-123')
    assert obs.current_correlation_id() == 'abc-123'
    ev = obs.emit('t', 'auto cid')
    assert ev['correlation_id'] == 'abc-123'
    assert obs.correlation_from_headers({'x-correlation-id': 'req-42'}) == 'req-42'
    assert obs.correlation_from_headers({'X-Correlation-ID': 'req-43'}) == 'req-43'
    # слишком длинный/невалидный -> новый
    gen = obs.correlation_from_headers({'x-correlation-id': 'x' * 100})
    assert gen != 'x' * 100 and len(gen) == 16
    assert obs.correlation_from_headers({}) != ''


def test_record_run_metrics_and_snapshot():
    obs.record_run({'mode': 'stream', 'provider': 'ollama', 'model': 'm1',
                    'elapsed_sec': 2.0, 'ttft_sec': 0.5, 'tokens': 100, 'tps': 50.0,
                    'provenance': {'mode': 'stream'}})
    obs.inc('llm.runs.extra')
    snap = obs.snapshot_metrics()
    assert snap['counters'].get('llm.runs') == 1
    assert snap['counters'].get('llm.runs.extra') == 1
    assert snap['gauges'].get('llm.ttft_sec.last') == 0.5
    assert snap['runs_kept'] == 1 and snap['runs_recent'][0]['mode'] == 'stream'
    assert snap['events']['total'] >= 1 and snap['events']['retention']['max_events'] == obs.MAX_EVENTS
    evs = obs.query(kind='llm.run')
    assert evs and evs[-1]['fields']['run']['provider'] == 'ollama'


def test_resources_unsupported_is_none_not_zero():
    res = obs.sample_resources()
    assert set(res.keys()) >= {'ram', 'vram', 'platform'}
    for name in ('ram', 'vram'):
        m = res[name]
        assert 'supported' in m
        if not m['supported']:
            # «unsupported ≠ 0»: None, а не 0.0
            assert m.get('used_gb') is None and m.get('total_gb') is None
        else:
            assert isinstance(m['used_gb'], float) and isinstance(m['total_gb'], float)


def test_obs_rest_endpoints_read_only():
    import importlib
    main = importlib.import_module('main')
    from fastapi.testclient import TestClient
    c = TestClient(main.app)

    obs.emit('test.endpoint', 'hello', correlation_id='cid-rest')
    r = c.get('/api/obs/events', headers={'X-Correlation-ID': 'req-1'})
    assert r.status_code == 200
    j = r.json()
    assert j['success'] is True and j['correlation_id'] == 'req-1'
    assert any(e['kind'] == 'test.endpoint' for e in j['events'])
    # self-событие эндпоинта тоже записалось с correlation id запроса
    assert any(e['kind'] == 'api.obs.events' and e['correlation_id'] == 'req-1' for e in j['events'])

    r = c.get('/api/obs/events', params={'kind': 'test.endpoint', 'correlation_id': 'cid-rest'})
    assert r.status_code == 200 and len(r.json()['events']) == 1

    r = c.get('/api/obs/metrics', headers={'X-Correlation-ID': 'req-2'})
    assert r.status_code == 200
    m = r.json()['metrics']
    assert r.json()['correlation_id'] == 'req-2'
    assert 'counters' in m and 'gauges' in m and 'resources' in m
    assert 'ram' in m['resources'] and 'vram' in m['resources']
    assert 'retention' in m['events']

    # read-only: mutating methods на /api/obs/* не объявлены (405/404, но не 500)
    r = c.post('/api/obs/events', json={})
    assert r.status_code in (403, 405)  # guard middleware / method not allowed
