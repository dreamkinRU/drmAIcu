# -*- coding: utf-8 -*-
"""lane47 R-137..R-146 (issue #193): DoD-аудит — docs/DOD_AUDIT.md + структурные инварианты §13 ROADMAP_CONSOLIDATED."""
import io
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DOD_FIELDS = ['R-137', 'R-138', 'R-139', 'R-140', 'R-141', 'R-142', 'R-143', 'R-144', 'R-145', 'R-146']


def _roadmap():
    return io.open(ROOT / 'docs' / 'ROADMAP_CONSOLIDATED.md', encoding='utf-8', newline='').read()


def _journal_lanes(text):
    sec13 = text.split('## 13.')[1]
    return [ln for ln in sec13.split('\n') if ln.startswith('| LANE')]


def test_dod_audit_doc_structure():
    path = ROOT / 'docs' / 'DOD_AUDIT.md'
    assert path.is_file(), 'docs/DOD_AUDIT.md missing'
    text = io.open(path, encoding='utf-8', newline='').read()
    assert text.split('\n', 1)[0].startswith('# '), 'DOD_AUDIT.md: первая строка должна быть H1'
    assert text.endswith('\n'), 'DOD_AUDIT.md: должен заканчиваться переводом строки'
    for rid in DOD_FIELDS:
        assert rid in text, 'DOD_AUDIT.md: нет %s' % rid
    assert 'LANE' in text and 'Issue' in text and 'PR' in text


def test_dod_audit_doc_no_secrets():
    from core.audit import scan_for_secrets
    text = io.open(ROOT / 'docs' / 'DOD_AUDIT.md', encoding='utf-8', newline='').read()
    assert scan_for_secrets(text) == [], 'DOD_AUDIT.md: найдены паттерны секретов'


def test_journal_lane_rows_have_refs():
    rows = _journal_lanes(_roadmap())
    assert len(rows) >= 30, '§13: слишком мало LANE-строк (%d)' % len(rows)
    n_issue = 0
    for row in rows:
        has_ref = (re.search(r'issue #\d+', row, re.I) or re.search(r'PR #\d+', row)
                   or re.search(r'R-\d{3}', row) or '`vibe/' in row)
        assert has_ref, 'LANE-строка без issue/PR/R-ID: %s' % row[:80]
        if re.search(r'issue #\d+', row, re.I):
            n_issue += 1
    assert n_issue >= 30, '§13: мало LANE-строк с issue # (%d)' % n_issue
    for row in rows:
        name = row.split('|')[1].strip()
        if re.match(r'LANE(4[3-7])', name):
            assert re.search(r'issue #\d+', row, re.I), 'волна 8 без issue: %s' % name


def test_dod_audit_covers_all_journal_lanes():
    text = io.open(ROOT / 'docs' / 'DOD_AUDIT.md', encoding='utf-8', newline='').read()
    for row in _journal_lanes(_roadmap()):
        name = row.split('|')[1].strip()
        assert name in text, 'DOD_AUDIT.md: нет lane %s из §13' % name


def test_roadmap_92_wave8_done():
    text = _roadmap()
    for rid in ('R-121', 'R-124', 'R-125', 'R-126', 'R-134', 'R-135', 'R-136'):
        row = next((ln for ln in text.split('\n') if ln.startswith('| %s |' % rid)), '')
        assert row and 'DONE' in row, '§9.2: %s не DONE' % rid
    assert re.search(r'Статус:\*\* DONE.*R-147|R-147.*DONE', text), '§9.2: R-147 не DONE'
    assert 'DONE (аудит)' in text, '§9.2: R-137..R-146 не отмечены как аудит'


def test_lane43_47_test_files_exist():
    for n, pat in ((43, 'test_lane43'), (44, 'test_lane44'), (45, 'test_lane45'), (46, 'test_lane46'), (47, 'test_dod_audit')):
        hits = [f for f in os.listdir(ROOT / 'tests') if f.startswith(pat)]
        assert hits, 'нет tests/%s*' % pat
