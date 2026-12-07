# -*- coding: utf-8 -*-
"""lane47 R-137..R-146 (issue #193): DoD-аудит — docs/DOD_AUDIT.md + структурные инварианты §13 ROADMAP_CONSOLIDATED."""
import io
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DOD_FIELDS = ['R-137', 'R-138', 'R-139', 'R-140', 'R-141', 'R-142', 'R-143', 'R-144', 'R-145', 'R-146']


def _roadmap():
    # P4 cutover: журнал живёт в docs/ROADMAP_JOURNAL.md (рендер из data/roadmap/journal.jsonl); §13 в CONSOLIDATED заморожена.
    return io.open(ROOT / 'docs' / 'ROADMAP_JOURNAL.md', encoding='utf-8', newline='').read()


def _journal_lanes(text):
    return [ln for ln in text.split('\n') if ln.startswith('| LANE')]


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
    # P4: §9.1/§9.2 вынесены в ROADMAP_ARCHIVE.md — проверяем там (как test_docs_hygiene для §3.3–3.6)
    arch = io.open(ROOT / 'docs' / 'ROADMAP_ARCHIVE.md', encoding='utf-8', newline='').read()
    text = _roadmap()
    for rid in ('R-121', 'R-124', 'R-125', 'R-126', 'R-134', 'R-135', 'R-136'):
        row = next((ln for ln in arch.split('\n') if ln.startswith('| %s |' % rid)), '')
        assert row and 'DONE' in row, '§9.2 (архив): %s не DONE' % rid
    assert re.search(r'Статус:\*\* DONE.*R-147|R-147.*DONE', arch), '§9.2 (архив): R-147 не DONE'
    assert 'DONE (аудит)' in arch, '§9.2 (архив): R-137..R-146 не отмечены как аудит'


def test_lane43_47_test_files_exist():
    for n, pat in ((43, 'test_lane43'), (44, 'test_lane44'), (45, 'test_lane45'), (46, 'test_lane46'), (47, 'test_dod_audit')):
        hits = [f for f in os.listdir(ROOT / 'tests') if f.startswith(pat)]
        assert hits, 'нет tests/%s*' % pat


import pytest
from datetime import datetime

_DATE_RE = re.compile(r'\d{2}\.\d{2}\.\d{4}')
_REF_RE = re.compile(r'issue #\d+|PR #\d+|R-\d{3}|`vibe/', re.I)


def _read_text(path):
    path = Path(path)
    assert path.is_file(), 'fail-closed: нет файла %s' % path
    return io.open(path, encoding='utf-8', newline='').read()


def _version():
    m = re.search(r"^VERSION\s*=\s*['\"]([^'\"]+)['\"]", _read_text(ROOT / 'version.py'), re.M)
    assert m, 'version.py: нет VERSION = \'x.y.z\''
    return m.group(1).strip()


def _sec13(text):
    # P4 cutover: §13 ROADMAP_CONSOLIDATED заморожена, журнал — таблица в ROADMAP_JOURNAL.md.
    assert '| Запись |' in text, 'ROADMAP_JOURNAL.md: нет таблицы журнала'
    return text


def _lane_rows(sec13):
    return [ln for ln in sec13.split('\n') if ln.startswith('| LANE')]


def _release_row(sec13, version):
    tag = 'RELEASE-%s' % version
    for ln in sec13.split('\n'):
        if ln.startswith('|'):
            cells = ln.split('|')
            if len(cells) > 1 and cells[1].strip() == tag:
                return ln
    raise AssertionError('§13: нет записи %s для VERSION=%s из version.py' % (tag, version))


def _check_lane_row(row):
    cells = row.split('|')
    assert len(cells) >= 4, 'LANE-строка без колонок: %s' % row[:80]
    valid = []
    for d in _DATE_RE.findall(cells[2]):
        try:
            datetime.strptime(d, '%d.%m.%Y')
            valid.append(d)
        except ValueError:
            pass
    assert valid, 'LANE-строка без валидной даты DD.MM.YYYY: %s' % row[:80]
    assert _REF_RE.search(row), 'LANE-строка без issue/PR/R-ID: %s' % row[:80]


def test_r180_release_record_matches_version():
    version = _version()
    row = _release_row(_sec13(_read_text(ROOT / 'docs' / 'ROADMAP_JOURNAL.md')), version)
    assert _DATE_RE.search(row.split('|')[2]), 'RELEASE-строка без даты: %s' % row[:80]


def test_r180_lane_rows_have_date_and_ref():
    rows = _lane_rows(_sec13(_read_text(ROOT / 'docs' / 'ROADMAP_JOURNAL.md')))
    assert len(rows) >= 30, '§13: мало LANE-строк (%d)' % len(rows)
    for row in rows:
        _check_lane_row(row)


def test_r180_dod_audit_covers_all_lanes():
    dod = _read_text(ROOT / 'docs' / 'DOD_AUDIT.md')
    for row in _lane_rows(_sec13(_read_text(ROOT / 'docs' / 'ROADMAP_JOURNAL.md'))):
        name = row.split('|')[1].strip()
        assert name in dod, 'DOD_AUDIT.md: нет lane %s из §13' % name


def test_r180_negative_release_missing_fails(tmp_path):
    version = _version()
    sec13 = _sec13(_read_text(ROOT / 'docs' / 'ROADMAP_JOURNAL.md'))
    row = _release_row(sec13, version)
    stripped = '\n'.join(ln for ln in sec13.split('\n') if ln != row)
    tmp = tmp_path / 'ROADMAP_CONSOLIDATED.md'
    tmp.write_text('## 13. Journal\n\n' + stripped + '\n', encoding='utf-8')
    with pytest.raises(AssertionError):
        _release_row(_sec13(_read_text(tmp)), version)


def test_r180_negative_lane_row_without_date_fails(tmp_path):
    sec13 = _sec13(_read_text(ROOT / 'docs' / 'ROADMAP_JOURNAL.md'))
    rows = _lane_rows(sec13)
    assert rows
    for bad_date in (' — ', ' 2026-11-30 ', ' 32.13.2026 '):
        cells = rows[0].split('|')
        cells[2] = bad_date
        with pytest.raises(AssertionError):
            _check_lane_row('|'.join(cells))
    cells = rows[0].split('|')
    cells[2] = ' — '
    replaced = sec13.replace(rows[0], '|'.join(cells))
    tmp = tmp_path / 'ROADMAP_CONSOLIDATED.md'
    tmp.write_text('## 13. Journal\n\n' + replaced + '\n', encoding='utf-8')
    with pytest.raises(AssertionError):
        for row in _lane_rows(_sec13(_read_text(tmp))):
            _check_lane_row(row)


def test_r180_missing_docs_fail_not_skip(tmp_path):
    with pytest.raises(AssertionError):
        _read_text(tmp_path / 'ROADMAP_CONSOLIDATED.md')
    with pytest.raises(AssertionError):
        _read_text(tmp_path / 'DOD_AUDIT.md')
    with pytest.raises(AssertionError):
        _read_text(tmp_path / 'version.py')
    with pytest.raises(AssertionError):
        _sec13('# документ без раздела 13\n')
