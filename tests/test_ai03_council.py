# -*- coding: utf-8 -*-
"""AI-03 (R-020): council/judge/pipeline — критерии судьи, provenance (кто/какая модель/какой prompt),
зависимости шагов pipeline; расширение существующей логики без переписывания.
REST GET /api/agents/runs (read-only)."""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_engine as AE
from core import obs as _obs

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _engine():
    return AE.AgentEngine({'ollama_url': 'http://127.0.0.1:11434'}, log_callback=lambda m, l: None)


class _FakeOllama:
    def chat(self, model, messages, stream=False, options=None):
        return [{'message': {'content': 'out-' + model}}]

    def list(self):
        return {'models': [{'name': 'm1'}]}


def _fake_query_factory(judge_text):
    async def fake_query(candidate, messages, timeout=120.0):
        content = messages[0]['content'] if messages else ''
        if 'ВАРИАНТ' in content.upper() or 'ИТОГОВЫЙ ВЕРДИКТ' in content.upper():
            return judge_text
        return 'ответ агента ' + str(candidate.get('name'))
    return fake_query


def test_judge_criteria_constant():
    assert 'correctness' in AE.JUDGE_CRITERIA and 'completeness' in AE.JUDGE_CRITERIA
    assert len(AE.JUDGE_CRITERIA) == 5


def test_parse_judge_winner():
    parse = AE.AgentEngine._parse_judge_winner
    resp = [{'name': 'A'}, {'name': 'B'}]
    assert parse('Лучший вариант #2', resp) == 1
    assert parse('Best is Agent #1', resp) == 0
    assert parse('Вариант 1', resp) == 0
    assert parse('никакого номера', resp) is None
    assert parse('Agent #9', resp) is None  # вне диапазона


def test_council_provenance_and_verdict():
    e = _engine()
    e._query_model = _fake_query_factory('ИТОГОВЫЙ ВЕРДИКТ СУДЬИ: лучший Вариант #2')
    _obs.reset()
    agents = [{'name': 'A1', 'provider': 'ollama', 'model': 'm1'},
              {'name': 'A2', 'provider': 'ollama', 'model': 'm2'}]

    async def run():
        return [ev async for ev in e.stream_council('prompt X', agents=agents,
                                                    judge={'name': 'Judge', 'provider': 'ollama', 'model': 'jm'})]

    evs = asyncio.run(run())
    kinds = [ev['type'] for ev in evs]
    assert 'agent_done' in kinds and 'judge_verdict' in kinds and 'meta' in kinds
    agent_done = [ev for ev in evs if ev['type'] == 'agent_done']
    assert all('prompt_sha256' in ev for ev in agent_done)
    assert agent_done[0]['prompt_sha256'] == AE._prompt_sha('prompt X')
    jv = [ev for ev in evs if ev['type'] == 'judge_verdict'][0]
    assert jv['winner_index'] == 1 and jv['winner_name'] == 'A2'
    assert jv['criteria'] == list(AE.JUDGE_CRITERIA)
    assert jv['judge'] == {'name': 'Judge', 'provider': 'ollama', 'model': 'jm'}
    meta = [ev for ev in evs if ev['type'] == 'meta'][0]
    prov = meta['provenance']
    assert prov['mode'] == 'council'
    assert prov['prompt_sha256'] == AE._prompt_sha('prompt X')
    assert len(prov['agents']) == 2 and all(a['ok'] for a in prov['agents'])
    assert prov['judge']['name'] == 'Judge' and prov['winner_index'] == 1
    runs = e.run_metrics()
    assert runs[-1]['mode'] == 'council' and runs[-1]['provenance']['winner_index'] == 1


def test_council_single_winner_provenance():
    e = _engine()
    e._query_model = _fake_query_factory('n/a')
    agents = [{'name': 'Only', 'provider': 'ollama', 'model': 'm1'}]

    async def run():
        return [ev async for ev in e.stream_council('p', agents=agents)]

    evs = asyncio.run(run())
    assert any(ev['type'] == 'single_winner' for ev in evs)
    meta = [ev for ev in evs if ev['type'] == 'meta'][0]
    prov = meta['provenance']
    assert prov['mode'] == 'council' and prov['judge'] is None
    assert prov['agents'][0]['name'] == 'Only'


def test_pipeline_step_provenance_and_chain():
    e = _engine()
    e._ollama = _FakeOllama()
    _obs.reset()
    steps = [{'name': 's1', 'provider': 'ollama', 'model': 'm1'},
             {'name': 's2', 'provider': 'ollama', 'model': 'm2'}]

    async def run():
        return [ev async for ev in e.stream_pipeline('prompt Y', steps=steps)]

    evs = asyncio.run(run())
    step_done = [ev for ev in evs if ev['type'] == 'step_done']
    assert len(step_done) == 2
    assert step_done[0]['provider'] == 'ollama' and step_done[0]['model'] == 'm1'
    meta = [ev for ev in evs if ev['type'] == 'meta'][0]
    prov = meta['provenance']
    assert prov['mode'] == 'pipeline'
    assert prov['prompt_sha256'] == AE._prompt_sha('prompt Y')
    assert [s['step'] for s in prov['steps']] == [1, 2]
    assert prov['steps'][1]['model'] == 'm2'
    assert 'sequential' in prov['chain']
    runs = e.run_metrics()
    assert runs[-1]['mode'] == 'pipeline' and len(runs[-1]['provenance']['steps']) == 2


def test_agents_runs_rest_endpoint():
    import importlib
    main = importlib.import_module('main')
    from fastapi.testclient import TestClient
    c = TestClient(main.app)
    r = c.get('/api/agents/runs', params={'limit': 5})
    assert r.status_code == 200
    j = r.json()
    assert j['success'] is True and isinstance(j['runs'], list)
