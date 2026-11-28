# -*- coding: utf-8 -*-
"""Lane4 FAILOVER (issue #109, R-052/R-053): e2e REST-тесты api/routes_failover.py (slim-окружение, без nicegui).

Тот же wiring, что в main.py: FastAPI() + local_origin_guard + plugin_router + ALL_ROUTERS
(теперь со failover_router). TestClient (httpx) + loopback-shim клиента. Fake-провайдер — через
POST /api/failover/simulate (script: 429/timeout/abort/5xx). Без Origin mutating -> 403 origin_required;
с валидным loopback-Origin -> 200; security/audit видит mutating failover-маршруты.
Запуск: python -m pytest tests/test_failover_api.py -q
"""
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core import obs as _obs  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
from core.router import failover as _fo  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

TEST_CATALOG = {
    'schema_version': 1,
    'providers': {
        'ollama': {'tier': 'local', 'models': [{'model': 'local-fast', 'free': True}]},
        'groq': {'tier': 'cloud', 'models': [{'model': 'groq-free', 'free': True}, {'model': 'groq-paid', 'free': False}]},
        'openrouter': {'tier': 'cloud', 'models': [{'model': 'or-free', 'free': True}]},
    },
}


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu failover e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    _obs.reset()
    monkeypatch.setattr(_fo, 'CONFIG_PATH', str(tmp_path / 'config.json'))
    monkeypatch.setattr(_fo, 'CONSENT_PATH', str(tmp_path / 'consent.json'))
    monkeypatch.setattr(_fo, 'JOURNAL_PATH', str(tmp_path / 'journal.jsonl'))
    monkeypatch.setattr(_fo, 'ROUTER_DIR', str(tmp_path))
    _fo.set_router(_fo.FailoverRouter(config={'cooldown_sec': 60, 'max_hops': 3}, catalog=TEST_CATALOG))
    yield tmp_path


def test_failover_router_registered():
    from api.routes_failover import router
    paths = {r.path for r in router.routes}
    for p in ('/api/failover/status', '/api/failover/explain', '/api/failover/metrics', '/api/failover/journal',
              '/api/failover/simulate', '/api/failover/run', '/api/failover/paid-consent', '/api/failover/reset-breakers'):
        assert p in paths, p
    init = open(os.path.join(BASE, 'api', '__init__.py'), encoding='utf-8').read()
    assert 'failover_router' in init.split('ALL_ROUTERS = ')[1]


def test_status_read_only(client):
    r = client.get('/api/failover/status')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['consent']['enabled'] is False
    assert data['policy']['switch_trigger'] == 'quota_429_only'
    assert data['chain'] and data['chain'][0]['tier'] == 'local'
    assert all(h['tier'] != 'cloud_paid' for h in data['chain'])
    assert data['excluded_paid']
    assert 'ram' in data['resources'] and 'vram' in data['resources']


def test_explain_read_only_shows_where_and_why(client):
    r = client.get('/api/failover/explain', params={'task': '{"kind":"code"}'})
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['policy']['switch_trigger'] == 'quota_429_only'
    assert data['first_hop']['provider'] == 'ollama'
    assert data['chain'][0]['tier'] == 'local' and data['chain'][0]['reason']
    assert any(h['tier'] == 'cloud_free' for h in data['chain'])
    assert data['excluded'] and all(h['tier'] == 'cloud_paid' for h in data['excluded'])


def test_metrics_read_only_with_429_only_target(client):
    r = client.get('/api/failover/metrics')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['targets']['switch_trigger'] == 'quota_429_only'
    assert data['targets']['max_hops'] == 3 and data['targets']['cooldown_sec'] == 60
    assert isinstance(data['counters'], dict) and isinstance(data['events'], list)


def test_journal_read_only(client):
    r = client.get('/api/failover/journal?limit=10')
    assert r.status_code == 200
    assert r.json()['success'] is True and isinstance(r.json()['journal'], list)


def test_mutating_failover_rejected_without_origin(client):
    for path, payload in (('/api/failover/simulate', {'task': {}, 'script': []}),
                          ('/api/failover/run', {'prompt': 'hi'}),
                          ('/api/failover/paid-consent', {'enabled': True}),
                          ('/api/failover/reset-breakers', {})):
        r = client.post(path, json=payload)
        assert r.status_code == 403, path
        assert r.json()['code'] == 'origin_required', path


def test_simulate_429_switches_and_journals(client):
    r = client.post('/api/failover/simulate', headers=GOOD_ORIGIN, json={
        'task': {'kind': 'code', 'q': 'привет'},
        'script': [
            {'status': 429, 'message': 'rate limit exceeded', 'headers': {'Retry-After': '30'}},
            {'status': 200, 'text': 'cloud answer'},
        ],
    })
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['mode'] == 'simulate'
    assert data['hops_used'] == 2
    assert data['attempts'][0]['trigger'] == 'quota_429' and data['attempts'][0]['status_code'] == 429
    assert data['correlation_id']
    jr = client.get('/api/failover/journal').json()['journal']
    assert any(j['kind'] == 'switch' and j['trigger'] == 'quota_429' for j in jr)
    m = client.get('/api/failover/metrics').json()
    assert m['counters'].get('router.switches:provider=ollama,tier=local') == 1


def test_simulate_timeout_and_500_do_not_switch(client):
    for script in ([{'kind': 'timeout'}], [{'status': 500, 'message': 'boom'}], [{'kind': 'abort'}]):
        r = client.post('/api/failover/simulate', headers=GOOD_ORIGIN, json={'task': {'q': 'x'}, 'script': script})
        assert r.status_code == 200
        data = r.json()
        assert data['success'] is False
        assert data['trigger'] is None
        assert len(data['attempts']) == 1, 'не-429 не переключает (ADR-12 §12.1)'
    jr = client.get('/api/failover/journal').json()['journal']
    assert sum(1 for j in jr if j['kind'] == 'no_switch') >= 3


def test_simulate_all_429_exhausts_max_hops(client):
    r = client.post('/api/failover/simulate', headers=GOOD_ORIGIN,
                    json={'task': {'q': 'x'}, 'script': [{'status': 429}] * 10})
    data = r.json()
    assert data['success'] is False and data['exhausted'] is True and data['hops_used'] == 3


def test_paid_consent_opt_in_enables_paid_hops(client):
    r = client.post('/api/failover/paid-consent', headers=GOOD_ORIGIN, json={'enabled': True, 'note': 'тест'})
    assert r.status_code == 200 and r.json()['consent']['enabled'] is True
    st = client.get('/api/failover/status').json()
    assert st['consent']['enabled'] is True
    assert st['excluded_paid'] == []
    assert any(h['tier'] == 'cloud_paid' for h in st['chain'])
    m = client.get('/api/failover/metrics').json()
    assert m['counters'].get('router.consent:enabled=on') == 1
    jr = client.get('/api/failover/journal').json()['journal']
    assert any(j['kind'] == 'consent' and j['paid_enabled'] is True for j in jr)
    r2 = client.post('/api/failover/paid-consent', headers=GOOD_ORIGIN, json={'enabled': False})
    assert r2.json()['consent']['enabled'] is False


def test_reset_breakers(client):
    client.post('/api/failover/simulate', headers=GOOD_ORIGIN,
                json={'task': {'q': 'x'}, 'script': [{'status': 429}, {'status': 200}]})
    st = client.get('/api/failover/status').json()
    assert any(v['state'] == 'open' for v in st['breakers'].values())
    r = client.post('/api/failover/reset-breakers', headers=GOOD_ORIGIN, json={})
    assert r.status_code == 200 and r.json()['success'] is True
    assert client.get('/api/failover/status').json()['breakers'] == {}


def test_run_empty_prompt_400(client):
    r = client.post('/api/failover/run', headers=GOOD_ORIGIN, json={'prompt': '  '})
    assert r.status_code == 400 and r.json()['code'] == 'empty_prompt'


def test_security_audit_lists_failover_mutating_routes(client):
    r = client.get('/api/security/audit')
    assert r.status_code == 200
    paths = {e['path'] for e in r.json()['mutating_api']}
    for p in ('/api/failover/simulate', '/api/failover/run', '/api/failover/paid-consent', '/api/failover/reset-breakers'):
        assert p in paths, p
