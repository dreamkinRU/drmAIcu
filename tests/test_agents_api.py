# -*- coding: utf-8 -*-
"""Lane6 COUNCIL (issue #117, R-057/R-059): REST-эндпоинты в api/routes_agents.py (e2e, slim — без nicegui).

Тот же wiring, что в main.py: FastAPI + local_origin_guard middleware + ALL_ROUTERS.
- GET /api/agents/events — read-only live trace Event Bus (ring + JSONL + stats);
- GET /api/agents/events/stream — SSE live trace (replay + max_events close);
- POST /api/agents/council — SSE council (раунды на small через core/router read-only, judge на large);
  mutating -> origin-guard SEC-01 (403 без Origin, 400 без task/agents).
Engine и router — моки (query_fn/_query_model, _default_router_lookup), EventBus — tmp_path.

Запуск: python -m pytest tests/test_agents_api.py -q
"""
import json
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
import core.agents as _agents_pkg  # noqa: E402
from core.agents.events import EventBus  # noqa: E402
import api.routes_agents as routes_agents  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}
AGENTS = [{'name': 'A1', 'provider': 'ollama', 'model': 'm1'},
          {'name': 'A2', 'provider': 'ollama', 'model': 'm2'}]


def build_app():
    app = FastAPI(title='drmAIcu agents e2e (lane6)')
    app.middleware('http')(local_origin_guard)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return app


class _FakeEngine:
    def __init__(self):
        self.runs = []

    def _get_judge_model(self):
        return {'name': 'Ollama: Big (judge)', 'provider': 'ollama', 'model': 'big:14b'}

    async def _query_model(self, candidate, messages, timeout=120.0):
        content = messages[-1]['content'] if messages else ''
        if 'ИТОГОВЫЙ ВЕРДИКТ' in content:
            return 'ИТОГОВЫЙ ВЕРДИКТ СУДЬИ: Вариант #2'
        if 'Проголосуй' in content:
            return 'Вариант #2'
        return 'ответ %s через %s/%s' % (candidate.get('name'), candidate.get('provider'), candidate.get('model'))

    def _record_run(self, mode, provider, model, elapsed, ttft, tokens, tps, provenance=None):
        entry = {'mode': mode, 'provider': provider, 'model': model,
                 'elapsed_sec': elapsed, 'ttft_sec': ttft, 'tokens': tokens, 'tps': tps,
                 'provenance': provenance}
        self.runs.append(entry)
        return entry


@pytest.fixture()
def client(tmp_path, monkeypatch):
    bus = EventBus(path=str(tmp_path / 'events.jsonl'))
    old_bus = _agents_pkg.get_bus()
    _agents_pkg.set_bus(bus)
    fake_engine = _FakeEngine()
    monkeypatch.setattr(routes_agents, 'get_engine', lambda: fake_engine)
    monkeypatch.setattr('core.agents.council._default_router_lookup',
                        lambda task: {'provider': 'ollama', 'model': 'small:1b', 'reason': 'local-first', 'latency_ms': 1})
    c = TestClient(build_app(), base_url='http://localhost:8080')
    c.fake_engine = fake_engine
    c.fake_bus = bus
    yield c
    _agents_pkg.set_bus(old_bus)


def _sse_events(body):
    out = []
    for block in body.split('\n\n'):
        line = block.strip()
        if line.startswith('data:'):
            out.append(json.loads(line[5:].strip()))
    return out


def test_events_get_readonly(client):
    client.fake_bus.emit('plan.created', {'agents': 2})
    client.fake_bus.emit('quota.warning', {'provider': 'groq'})
    r = client.get('/api/agents/events', params={'limit': 50})
    assert r.status_code == 200
    j = r.json()
    assert j['success'] is True
    assert [e['event'] for e in j['events']] == ['plan.created', 'quota.warning']
    assert j['journal'] and j['journal'][0]['event'] == 'plan.created'
    assert 'done' in j['stats']['event_types'] and j['stats']['persisted'] is True
    r2 = client.get('/api/agents/events', params={'event': 'quota.warning'})
    assert [e['event'] for e in r2.json()['events']] == ['quota.warning']


def test_events_stream_sse_replay_and_close(client):
    for i in range(4):
        client.fake_bus.emit('step.started', {'i': i})
    with client.stream('GET', '/api/agents/events/stream',
                       params={'limit': 10, 'max_events': 3, 'max_wait_sec': 2}) as r:
        assert r.status_code == 200
        assert r.headers['content-type'].startswith('text/event-stream')
        body = r.read().decode('utf-8')
    evs = _sse_events(body)
    assert len(evs) == 3
    assert [e['payload']['i'] for e in evs] == [0, 1, 2]


def test_council_post_requires_origin(client):
    r = client.post('/api/agents/council', json={'task': 'x', 'agents': AGENTS})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'


def test_council_post_validation(client):
    r = client.post('/api/agents/council', json={'task': '  ', 'agents': AGENTS}, headers=GOOD_ORIGIN)
    assert r.status_code == 400
    r = client.post('/api/agents/council', json={'task': 'x', 'agents': []}, headers=GOOD_ORIGIN)
    assert r.status_code == 400


def test_council_post_sse_flow_and_provenance(client):
    payload = {'task': 'сложная задача для совета', 'agents': AGENTS, 'rounds': 2}
    with client.stream('POST', '/api/agents/council', json=payload, headers=GOOD_ORIGIN) as r:
        assert r.status_code == 200
        body = r.read().decode('utf-8')
    evs = _sse_events(body)
    kinds = [e['type'] for e in evs]
    assert kinds[-1] == 'done'
    for k in ('status', 'round_start', 'agent_done', 'round', 'vote', 'judge_verdict', 'meta'):
        assert k in kinds, k
    jv = [e for e in evs if e['type'] == 'judge_verdict'][0]
    assert jv['winner_index'] == 1 and jv['winner_name'] == 'A2'
    assert jv['judge']['model'] == 'big:14b'  # judge на large (default из engine)
    meta = [e for e in evs if e['type'] == 'meta'][0]
    prov = meta['provenance']
    assert prov['mode'] == 'council' and prov['council'] == 'phase-d'
    assert prov['winner_index'] == 1 and len(prov['votes']) == 2
    assert all(rr['model'] == 'small:1b' for rr in prov['rounds'])  # раунды на small (router lookup mock)
    agent_done = [e for e in evs if e['type'] == 'agent_done']
    assert all(e['model'] == 'small:1b' for e in agent_done)
    runs = client.fake_engine.runs
    assert runs and runs[-1]['mode'] == 'council' and runs[-1]['provenance']['council'] == 'phase-d'
    journal_events = [row['event'] for row in client.fake_bus.journal_read(limit=100)]
    for required in ('plan.created', 'council.start', 'council.round', 'council.vote', 'council.verdict', 'done'):
        assert required in journal_events, required
    r = client.get('/api/agents/events', params={'event': 'council.verdict'})
    assert r.status_code == 200 and r.json()['events']
