# -*- coding: utf-8 -*-
"""AI-04 (R-021): bootstrap-контекст агента — ROADMAP+HANDOFF из allowlist, read-only доступ."""
import io
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_engine as AE  # module-object: api/shared.get_engine() перезагружает модуль через importlib.reload

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_bootstrap_allowlist_is_roadmap_plus_handoff_only():
    # P7: ROADMAP теперь живой план (CONSOLIDATED), JOURNAL — виртуальный (рендер из journal)
    assert set(AE.BOOTSTRAP_DOCS) == {'ROADMAP', 'HANDOFF'}
    assert AE.BOOTSTRAP_DOCS['ROADMAP'] == 'docs/ROADMAP_CONSOLIDATED.md'
    assert AE.BOOTSTRAP_DOCS['HANDOFF'] == 'docs/HANDOFF.md'
    assert set(AE.BOOTSTRAP_VIRTUAL) == {'JOURNAL'}
    for rel in AE.BOOTSTRAP_DOCS.values():
        assert os.path.isfile(os.path.join(BASE, rel)), rel


def test_read_bootstrap_doc_read_only_allowlist():
    r = AE.read_bootstrap_doc('ROADMAP', max_chars=2000)
    assert r['doc'] == 'ROADMAP' and r['path'] == 'docs/ROADMAP_CONSOLIDATED.md'
    assert r['chars'] <= 2000 and r['truncated'] is True
    raw = io.open(os.path.join(BASE, 'docs', 'ROADMAP_CONSOLIDATED.md'), encoding='utf-8', newline='').read()
    norm = lambda s: s.replace('\r\n', '\n')  # Windows checkout CRLF vs read_text LF
    assert norm(raw).startswith(norm(r['content'])[:1900])  # content = raw[:N] + маркер обрезки

    assert 'error' in AE.read_bootstrap_doc('nope')
    assert 'error' in AE.read_bootstrap_doc('../version.py')
    assert 'error' in AE.read_bootstrap_doc('../../etc/passwd')


def test_engine_bootstrap_context_read_only_and_lazy():
    e = AE.AgentEngine({'ollama_url': 'http://127.0.0.1:11434'}, log_callback=lambda m, l: None)
    before = {rel: io.open(os.path.join(BASE, rel), 'rb').read() for rel in AE.BOOTSTRAP_DOCS.values()}

    r = e.bootstrap_context(docs=['ROADMAP', 'HANDOFF'], max_chars=4000)
    assert r['read_only'] is True
    assert 'BOOTSTRAP DOC: ROADMAP' in r['context']
    assert 'BOOTSTRAP DOC: HANDOFF' in r['context']
    assert [d['doc'] for d in r['docs']] == ['ROADMAP', 'HANDOFF']
    assert r['chars'] == len(r['context'])

    r_default = e.bootstrap_context()
    assert set(d['doc'] for d in r_default['docs']) == {'ROADMAP', 'HANDOFF'}

    after = {rel: io.open(os.path.join(BASE, rel), 'rb').read() for rel in AE.BOOTSTRAP_DOCS.values()}
    assert before == after, 'bootstrap_context обязан быть read-only'

    r_one = e.bootstrap_context(docs=['HANDOFF'], max_chars=1000)
    assert [d['doc'] for d in r_one['docs']] == ['HANDOFF']
    assert 'BOOTSTRAP DOC: ROADMAP' not in r_one['context']


def test_bootstrap_route_is_read_only(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import api.routes_agents as ra

    calls = []

    class _FakeEngine:
        def bootstrap_context(self, docs=None, max_chars=None):
            calls.append({'docs': docs, 'max_chars': max_chars})
            return {'read_only': True, 'docs': [{'doc': 'ROADMAP', 'path': 'docs/ROADMAP.md', 'chars': 10}],
                    'chars': 10, 'context': '--- BOOTSTRAP DOC: ROADMAP ---'}

    monkeypatch.setattr(ra, 'get_engine', lambda: _FakeEngine())
    app = FastAPI()
    app.include_router(ra.router)
    client = TestClient(app, base_url='http://localhost:8080')

    r = client.get('/api/agents/bootstrap-context?docs=ROADMAP,HANDOFF&max_chars=2000')
    assert r.status_code == 200
    j = r.json()
    assert j['success'] is True and j['read_only'] is True
    assert j['chars'] == 10 and 'BOOTSTRAP DOC' in j['context']
    assert calls[-1]['docs'] == ['ROADMAP', 'HANDOFF'] and calls[-1]['max_chars'] == 2000

    r = client.get('/api/agents/bootstrap-context')
    assert r.json()['success'] is True
    assert calls[-1]['docs'] is None  # дефолт: весь allowlist

    r = client.get('/api/agents/bootstrap-context?max_chars=10')
    assert calls[-1]['max_chars'] == 500  # clamp снизу


def test_bootstrap_journal_virtual_renders_summary():
    # P7: JOURNAL — рендер последних записей журнала (§13 pre-cutover), read-only, не сырой jsonl
    r = AE.read_bootstrap_doc('JOURNAL', max_chars=3000)
    assert r['doc'] == 'JOURNAL' and r['path'] == 'data/roadmap/journal.jsonl'
    assert 'error' not in r
    assert '| Запись | Дата | Решение |' in r['content']
    assert 'LANE' in r['content']
    assert r['chars'] <= 3000
