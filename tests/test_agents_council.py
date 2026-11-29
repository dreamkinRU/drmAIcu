# -*- coding: utf-8 -*-
"""Lane6 COUNCIL (issue #117, R-057/AGENT-01): core.agents.council — run_council/stream_council.

Расширение AI-03 (R-020): несколько агентов спорят (раунды на small модели через core/router lookup,
read-only) и голосуют; финальный вердикт judge — на large. Provenance: кто предложил, какой вердикт.
LLM — моки/deterministic fixtures (query_fn), EventBus — tmp_path. Journal council-раундов.

Запуск: python -m pytest tests/test_agents_council.py -q
"""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.agents import council as AC
from core.agents.events import EventBus
from core.agents.provenance import prompt_sha256, verdict_sha256

AGENTS = [{'name': 'A1', 'provider': 'ollama', 'model': 'm1'},
          {'name': 'A2', 'provider': 'ollama', 'model': 'm2'}]

FAKE_ROUTER = lambda task: {'provider': 'ollama', 'model': 'small:1b', 'reason': 'local-first', 'latency_ms': 1}  # noqa: E731


def _fake_query_factory(judge_text='ИТОГОВЫЙ ВЕРДИКТ СУДЬИ: Вариант #2'):
    async def fake_query(candidate, messages, timeout=120.0):
        content = messages[-1]['content'] if messages else ''
        if 'ИТОГОВЫЙ ВЕРДИКТ' in content:
            return judge_text
        if 'Проголосуй' in content:
            return 'Вариант #2'
        return 'ответ агента %s (модель %s)' % (candidate.get('name'), candidate.get('model'))
    return fake_query


def _run(coro):
    return asyncio.run(coro)


def test_parse_choice():
    assert AC._parse_choice('Вариант #2', 3) == 1
    assert AC._parse_choice('Best is Agent #1', 2) == 0
    assert AC._parse_choice('вариант 3', 3) == 2
    assert AC._parse_choice('Вариант #9', 2) is None
    assert AC._parse_choice('ничего', 2) is None


def test_run_council_verdict_votes_provenance(tmp_path):
    bus = EventBus(path=str(tmp_path / 'events.jsonl'))
    res = _run(AC.run_council('сложная задача X', AGENTS, judge_model='groq/llama-70b',
                              rounds=2, query_fn=_fake_query_factory(), bus=bus,
                              router_lookup=FAKE_ROUTER))
    assert set(res.keys()) >= {'verdict', 'votes', 'provenance'}
    assert res['winner_index'] == 1 and res['winner_name'] == 'A2'
    assert 'ответ агента A2' in res['verdict']
    assert [(v['voter']['name'], v['choice_index']) for v in res['votes']] == [('A1', 1), ('A2', 1)]
    p = res['provenance']
    assert p['mode'] == 'council' and p['council'] == 'phase-d'
    assert p['prompt_sha256'] == prompt_sha256('сложная задача X')
    assert p['verdict_sha256'] == verdict_sha256(res['verdict'])
    assert [r['round'] for r in p['rounds']] == [1, 2]
    assert all(r['model'] == 'small:1b' and r['provider'] == 'ollama' for r in p['rounds'])
    assert p['judge'] == {'name': 'groq/llama-70b (judge)', 'provider': 'groq', 'model': 'llama-70b'}
    assert len(p['agents']) == 2 and all(a['ok'] for a in p['agents'])
    assert p['router'][0]['role'] == 'rounds' and p['router'][1]['role'] == 'judge'
    events = [e['event'] for e in bus.query(limit=100)]
    for required in ('plan.created', 'council.start', 'step.started', 'council.round',
                     'council.vote', 'council.verdict', 'done'):
        assert required in events, required
    assert bus.query(limit=100, event='step.started').__len__() == 2
    journal = bus.journal_read(limit=100)
    assert any(r['event'] == 'council.verdict' for r in journal)


def test_rounds_model_from_router_readonly_and_fallback(tmp_path):
    bus = EventBus(path=str(tmp_path / 'events.jsonl'))
    res = _run(AC.run_council('t', AGENTS, rounds=1, query_fn=_fake_query_factory(), bus=bus,
                              router_lookup=lambda task: {'provider': 'ollama', 'model': 'tiny:0.5b', 'reason': 'capability'}))
    assert all(r['model'] == 'tiny:0.5b' for r in res['provenance']['rounds'])
    res2 = _run(AC.run_council('t', AGENTS, rounds=1, query_fn=_fake_query_factory(), bus=bus,
                               router_lookup=lambda task: {'provider': '', 'model': '', 'reason': 'matrix empty'}))
    assert res2['provenance']['rounds'][0]['model'] == AC.FALLBACK_ROUND_MODEL['model']
    res3 = _run(AC.run_council('t', AGENTS, rounds=1, query_fn=_fake_query_factory(), bus=bus,
                               router_lookup=lambda task: (_ for _ in ()).throw(RuntimeError('router down'))))
    assert res3['provenance']['rounds'][0]['model'] == AC.FALLBACK_ROUND_MODEL['model']


def test_single_agent_single_winner_no_judge(tmp_path):
    bus = EventBus(path=str(tmp_path / 'events.jsonl'))
    res = _run(AC.run_council('p', AGENTS[:1], judge_model='ollama/big', rounds=1,
                              query_fn=_fake_query_factory(), bus=bus, router_lookup=FAKE_ROUTER))
    assert res['winner_index'] == 0 and res['winner_name'] == 'A1'
    assert res['provenance']['judge'] is None
    assert 'ответ агента A1' in res['verdict']


def test_all_agents_fail_returns_error(tmp_path):
    bus = EventBus(path=str(tmp_path / 'events.jsonl'))

    async def bad(candidate, messages, timeout=120.0):
        raise RuntimeError('boom')

    res = _run(AC.run_council('Z', AGENTS, query_fn=bad, bus=bus, router_lookup=FAKE_ROUTER))
    assert res['verdict'] is None and res['winner_index'] is None
    assert res['error'] and res['provenance']['winner_index'] is None
    events = [e['event'] for e in bus.query(limit=100)]
    assert 'error' in events and 'done' in events


def test_validation_errors(tmp_path):
    bus = EventBus(path=str(tmp_path / 'events.jsonl'))
    with pytest.raises(ValueError):
        _run(AC.run_council('', AGENTS, query_fn=_fake_query_factory(), bus=bus))
    with pytest.raises(ValueError):
        _run(AC.run_council('t', AGENTS, query_fn=None, bus=bus))
    with pytest.raises(ValueError):
        _run(AC.run_council('t', [], query_fn=_fake_query_factory(), bus=bus))
    with pytest.raises(ValueError):
        _run(AC.run_council('t', [{'name': 'off', 'enabled': False}], query_fn=_fake_query_factory(), bus=bus))


def test_stream_council_event_sequence(tmp_path):
    bus = EventBus(path=str(tmp_path / 'events.jsonl'))

    async def run():
        return [ev async for ev in AC.stream_council('задача Y', AGENTS, judge_model={'provider': 'ollama', 'model': 'big:14b', 'name': 'J'},
                                                      rounds=2, query_fn=_fake_query_factory(), bus=bus,
                                                      router_lookup=FAKE_ROUTER)]

    evs = _run(run())
    kinds = [e['type'] for e in evs]
    assert kinds[0] == 'status' and kinds[-1] == 'done'
    for k in ('round_start', 'agent_done', 'round', 'vote', 'judge_verdict', 'meta'):
        assert k in kinds, k
    jv = [e for e in evs if e['type'] == 'judge_verdict'][0]
    assert jv['winner_index'] == 1 and jv['judge']['model'] == 'big:14b'
    meta = [e for e in evs if e['type'] == 'meta'][0]
    assert meta['provenance']['mode'] == 'council' and meta['provenance']['council'] == 'phase-d'
    assert meta['provenance']['prompt_sha256'] == prompt_sha256('задача Y')


def test_stream_council_error_event_on_bad_input(tmp_path):
    bus = EventBus(path=str(tmp_path / 'events.jsonl'))

    async def run():
        return [ev async for ev in AC.stream_council('', AGENTS, query_fn=_fake_query_factory(), bus=bus)]

    evs = _run(run())
    assert evs[-1]['type'] == 'done'
    assert any(e['type'] == 'error' for e in evs)


def test_disabled_agents_are_skipped(tmp_path):
    bus = EventBus(path=str(tmp_path / 'events.jsonl'))
    agents = AGENTS + [{'name': 'OFF', 'enabled': False}]
    res = _run(AC.run_council('t', agents, rounds=1, query_fn=_fake_query_factory(), bus=bus,
                              router_lookup=FAKE_ROUTER))
    assert [a['name'] for a in res['provenance']['agents']] == ['A1', 'A2']


def test_zero_elapsed_no_division_error(tmp_path, monkeypatch):
    """Регрессия CI ubuntu: быстрый прогон (моки) давал total_elapsed -> 0.0 после round(...,2) и ZeroDivisionError в tps."""
    bus = EventBus(path=str(tmp_path / 'events.jsonl'))
    monkeypatch.setattr(AC.time, 'perf_counter', lambda: 1000.0)  # elapsed == 0
    res = _run(AC.run_council('t', AGENTS, judge_model='ollama/big', rounds=1,
                              query_fn=_fake_query_factory(), bus=bus, router_lookup=FAKE_ROUTER))
    assert res['winner_index'] == 1 and res['verdict']
    evs = [e for e in bus.query(limit=100)]
    assert evs[-1]['event'] == 'done'
