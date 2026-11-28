# -*- coding: utf-8 -*-
"""Lane6 COUNCIL (issue #117, R-059/AGENT-03): core.agents.events — EventBus.

Allowlist событий (plan.created..done + council.*), emit/subscribe (exact, prefix.*, '*'),
ring buffer retention, JSONL journal (append, redaction SEC-02, symlink -> skip), эмит в core/obs
(read-only). Runtime — tmp_path, реальный data/agents не используется.

Запуск: python -m pytest tests/test_agents_events.py -q
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import obs as _obs
from core.agents import events as AE
from core.agents.events import EventBus

REQUIRED_EVENTS = {
    'plan.created', 'step.started', 'tool.call', 'tool.result', 'file.diff',
    'screen.snapshot', 'router.switch', 'quota.warning', 'confirm.request', 'error', 'done',
}


def test_event_types_allowlist_covers_required():
    assert REQUIRED_EVENTS <= set(AE.EVENT_TYPES)
    assert {'council.start', 'council.round', 'council.vote', 'council.verdict'} <= set(AE.COUNCIL_EVENT_TYPES)
    assert AE.ALL_EVENT_TYPES == AE.EVENT_TYPES | AE.COUNCIL_EVENT_TYPES


def test_emit_record_shape_and_unknown_rejected(tmp_path):
    bus = EventBus(path=str(tmp_path / 'events.jsonl'))
    rec = bus.emit('plan.created', {'task': 'x', 'agents': 2}, correlation_id='cid1')
    assert rec['seq'] == 1 and rec['event'] == 'plan.created'
    assert rec['ts'].endswith('Z') and rec['correlation_id'] == 'cid1'
    assert rec['payload'] == {'task': 'x', 'agents': 2}
    with pytest.raises(ValueError):
        bus.emit('not.a.known.event', {})
    with pytest.raises(ValueError):
        bus.emit('UPPER.case', {})
    with pytest.raises(ValueError):
        bus.emit('../etc/passwd', {})


def test_subscribe_exact_prefix_star_and_unsubscribe(tmp_path):
    bus = EventBus(path=str(tmp_path / 'events.jsonl'))
    got_exact, got_prefix, got_all = [], [], []
    s1 = bus.subscribe('council.vote', got_exact.append)
    s2 = bus.subscribe('council.*', got_prefix.append)
    s3 = bus.subscribe('*', got_all.append)
    bus.emit('council.vote', {'voter': 'A'})
    bus.emit('council.round', {'round': 1})
    bus.emit('done', {})
    assert [r['event'] for r in got_exact] == ['council.vote']
    assert [r['event'] for r in got_prefix] == ['council.vote', 'council.round']
    assert [r['event'] for r in got_all] == ['council.vote', 'council.round', 'done']
    assert bus.unsubscribe(s1) is True
    bus.emit('council.vote', {'voter': 'B'})
    assert len(got_exact) == 1 and len(got_prefix) == 3
    assert bus.unsubscribe('missing') is False
    assert bus.subscriber_count() == 2


def test_ring_buffer_retention_and_query_filters(tmp_path):
    bus = EventBus(path=str(tmp_path / 'events.jsonl'), max_events=3)
    for i in range(6):
        bus.emit('step.started', {'i': i}, correlation_id='c%d' % (i % 2))
    rows = bus.query(limit=10)
    assert len(rows) == 3 and [r['payload']['i'] for r in rows] == [3, 4, 5]
    assert len(bus.query(limit=10, event='step.started')) == 3
    assert len(bus.query(limit=10, event='done')) == 0
    assert len(bus.query(limit=10, correlation_id='c0')) == 1
    assert bus.query(limit=1)[-1]['payload']['i'] == 5


def test_journal_jsonl_persist_and_read(tmp_path):
    path = str(tmp_path / 'events.jsonl')
    bus = EventBus(path=path)
    bus.emit('tool.call', {'tool': 'git.status', 'api_key': 'secret-value'})
    bus.emit('tool.result', {'ok': True})
    bus.emit('error', {'error': 'x'})
    rows = bus.journal_read()
    assert [r['event'] for r in rows] == ['tool.call', 'tool.result', 'error']
    assert rows[0]['payload']['api_key'] == '***'
    assert rows[0]['payload']['tool'] == 'git.status'
    assert bus.journal_read(event='error')[0]['payload']['error'] == 'x'
    with open(path, 'r', encoding='utf-8') as f:
        raw = f.read()
    assert 'secret-value' not in raw
    assert all(json.loads(ln)['seq'] for ln in raw.strip().splitlines())
    st = bus.stats()
    assert st['persisted'] is True and st['journal_bytes'] > 0
    assert st['events']['total'] == 3 and st['events']['kept'] == 3


def test_journal_symlink_is_skipped(tmp_path):
    if os.name != 'posix':
        pytest.skip('symlink test — posix only')
    target = tmp_path / 'real.jsonl'
    link = tmp_path / 'events.jsonl'
    os.symlink(target, link)
    bus = EventBus(path=str(link))
    rec = bus.emit('done', {})  # не падает, запись пропущена
    assert rec['event'] == 'done'
    assert bus.journal_read() == []
    assert bus.stats()['persisted'] is False


def test_emit_goes_to_obs_readonly(tmp_path):
    _obs.reset()
    bus = EventBus(path=str(tmp_path / 'events.jsonl'))
    bus.emit('quota.warning', {'provider': 'groq'})
    rows = _obs.query(kind='agent.event')
    assert rows and rows[-1]['fields']['event'] == 'quota.warning'
    assert _obs.store()._counters.get('agents.event:event=quota.warning') == 1


def test_module_singleton_and_reset(tmp_path):
    AE.reset_bus(path=str(tmp_path / 'e.jsonl'))
    AE.emit('done', {'ok': True})
    assert AE.query(limit=5)[-1]['event'] == 'done'
    assert isinstance(AE.get_bus(), EventBus)
    AE.set_bus(EventBus(path=str(tmp_path / 'e2.jsonl')))
    assert AE.get_bus().path.endswith('e2.jsonl')
    AE.reset_bus(path=str(tmp_path / 'e3.jsonl'))
    assert AE.get_bus().path.endswith('e3.jsonl') and AE.query() == []
