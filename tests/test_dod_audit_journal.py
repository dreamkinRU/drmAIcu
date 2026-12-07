# -*- coding: utf-8 -*-
"""P3: DoD-аудит поверх journal-формата (legacy md-тесты не тронуты до P5).

Источник — реальная §13, конвертированная миграцией P1 (parse_sec13), т.е.
проверяем, что journal.jsonl несёт все данные, нужные аудиту.
"""
import io
import re
from pathlib import Path

from core import roadmap_journal as rj
from scripts.migrate_sec13_to_journal import parse_sec13

ROOT = Path(__file__).resolve().parent.parent


def _records():
    # P4 cutover: активный источник — journal.jsonl (runtime), иначе md (§13 / рендер ROADMAP_JOURNAL.md).
    import os
    if os.path.exists(rj.journal_path(ROOT)):
        return rj.read_records(ROOT)
    return rj.records_from_roadmap_md(ROOT)


def _version():
    m = re.search(r"^VERSION\s*=\s*['\"]([^'\"]+)['\"]",
                  io.open(ROOT / 'version.py', encoding='utf-8', newline='').read(), re.M)
    return m.group(1).strip()


def test_journal_lane_records_have_date_and_refs():
    lanes = [r for r in _records() if r['type'] == 'lane']
    assert len(lanes) >= 30, 'journal: мало LANE-записей (%d)' % len(lanes)
    n_issue = 0
    for rec in lanes:
        assert rj.validate_date(rec['date']), rec['id']
        assert rec['refs'], 'LANE без refs: %s' % rec['id']
        if any(x.lower().startswith('issue #') for x in rec['refs']):
            n_issue += 1
    assert n_issue >= 30, 'journal: мало LANE с issue # (%d)' % n_issue


def test_journal_release_record_matches_version():
    v = _version()
    rel = [r for r in _records() if r['id'] == 'RELEASE-%s' % v]
    assert rel, 'journal: нет RELEASE-%s' % v
    assert rel[0]['type'] == 'release' and rel[0]['version'] == v


def test_journal_records_validate_and_render_roundtrip():
    records = _records()
    for rec in records:
        assert rj.validate_record(rec) == [], rec['id']
    rendered = rj.render_markdown(records)
    again = parse_sec13('## 13. x\n\n' + rendered)
    assert [r['id'] for r in again] == [r['id'] for r in records]
