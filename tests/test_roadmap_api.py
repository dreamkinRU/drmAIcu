# -*- coding: utf-8 -*-
"""P6: read-only /api/roadmap/* — journal/status, pre-cutover fallback на §13."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from api.routes_roadmap import s_roadmap_journal, s_roadmap_status  # noqa: E402


def _body(resp):
    return json.loads(resp.body.decode('utf-8'))


def test_journal_endpoint_reads_journal():
    # P4 cutover: источник — journal.jsonl (runtime) или рендер docs/ROADMAP_JOURNAL.md; pre-cutover — §13 md.
    resp = s_roadmap_journal(limit=50, type='lane')
    data = _body(resp)
    assert data['success'] is True
    assert data['source'] in ('sec13-md', 'journal-md', 'journal.jsonl')
    assert data['total'] >= 30
    assert all(r['type'] == 'lane' for r in data['records'])


def test_journal_endpoint_limit():
    resp = s_roadmap_journal(limit=5, type='')
    data = _body(resp)
    assert len(data['records']) == 5


def test_status_endpoint():
    data = _body(s_roadmap_status())
    assert data['success'] is True
    assert data['journal_source'] in ('md', 'jsonl')
    assert data['records'] >= 30
    assert data['lanes'] >= 30
    assert data['releases'] >= 1
    assert data['version'] and data['version'].count('.') == 2


def test_journal_endpoint_jsonl_source(tmp_path, monkeypatch):
    from core import roadmap_journal as rj
    from api import routes_roadmap as rr
    monkeypatch.setattr(rr, 'ROOT', str(tmp_path))
    (tmp_path / 'data' / 'roadmap').mkdir(parents=True)
    (tmp_path / 'data' / 'roadmap' / 'config.json').write_text(
        json.dumps({'schema_version': 1, 'journal_source': 'jsonl', 'shadow': False}), encoding='utf-8')
    rj.append_record(str(tmp_path), {'type': 'lane', 'id': 'LANE-API-1', 'date': '06.12.2026',
                                     'refs': ['issue #1'], 'summary': 'api test'})
    data = _body(rr.s_roadmap_journal(limit=10, type=''))
    assert data['source'] == 'journal.jsonl'
    assert data['records'][0]['id'] == 'LANE-API-1'
