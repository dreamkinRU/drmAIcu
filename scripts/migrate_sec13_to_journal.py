# -*- coding: utf-8 -*-
"""P1: миграция §13 ROADMAP_CONSOLIDATED.md → data/roadmap/journal.jsonl.

Безопасность: конверсия append-only в НОВЫЙ файл, md не меняется.
Abort при любом несовпадении (count/id-set/рендер), journal не пишется.
Запуск: python scripts/migrate_sec13_to_journal.py [--apply] (по умолчанию dry-run).
"""
import hashlib
import io
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import roadmap_journal as rj

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROADMAP = os.path.join(ROOT, 'docs', 'ROADMAP_CONSOLIDATED.md')

_REF_RE = re.compile(r'issue #\d+|PR #\d+|R-\d{3}|vibe/[A-Za-z0-9._/-]+', re.I)
_DATE_RE = re.compile(r'\d{2}\.\d{2}\.\d{4}')


def sec13_lines(text):
    assert '## 13.' in text, 'ROADMAP_CONSOLIDATED.md: нет §13'
    sec = text.split('## 13.', 1)[1]
    nxt = re.search(r'^## ', sec, re.M)
    sec = sec[:nxt.start()] if nxt else sec
    return [ln for ln in sec.split('\n') if ln.startswith('|') and not ln.startswith('|---')]


def _norm_date(raw):
    m = re.search(r'\d{2}(?:[–-]\d{2})?\.\d{2}\.\d{4}', raw or '')
    if not m:
        return None
    return re.sub(r'(\d{2})[–-]\d{2}(\.\d{2}\.\d{4})', r'\1\2', m.group(0))


def row_to_record(cells):
    rid, raw_date, summary = cells[0], cells[1], cells[2]
    date = _norm_date(raw_date)
    if not date or not rj.validate_date(date):
        raise ValueError('row without valid date: %r' % rid)
    refs = _REF_RE.findall(summary)
    if rid.startswith('RELEASE-'):
        version = rid[len('RELEASE-'):]
        rec = {'type': 'release', 'id': rid, 'version': version, 'date': date, 'refs': refs, 'summary': summary}
    elif rid.startswith('LANE'):
        rec = {'type': 'lane', 'id': rid, 'date': date, 'refs': refs, 'summary': summary}
    else:
        rec = {'type': 'note', 'id': rid, 'date': date, 'refs': refs, 'summary': summary}
    errors = rj.validate_record(rec)
    if errors:
        raise ValueError('invalid record from row %r: %s' % (rid, '; '.join(errors)))
    return rec


def parse_sec13(text):
    """§13 table → список records. Падает на любой невалидной строке."""
    records = []
    for ln in sec13_lines(text):
        if ln.startswith('| Запись |'):
            continue
        cells = [c.strip() for c in ln.split('|')[1:-1]]
        if len(cells) < 3:
            raise ValueError('bad row (need 3 cells): %r' % ln[:80])
        records.append(row_to_record(cells))
    return records


def verify(records, text):
    """Доказательство миграции: count + id-set + рендер round-trip через parse."""
    rows = [ln for ln in sec13_lines(text) if not ln.startswith('| Запись |')]
    if len(rows) != len(records):
        raise AssertionError('count mismatch: %d rows vs %d records' % (len(rows), len(records)))
    row_ids = [ln.split('|')[1].strip() for ln in rows]
    rec_ids = [r['id'] for r in records]
    if row_ids != rec_ids:
        raise AssertionError('id order mismatch')
    rendered = rj.render_markdown(records)
    again = parse_sec13('## 13. x\n\n' + rendered)
    if [r['id'] for r in again] != rec_ids:
        raise AssertionError('render round-trip mismatch')
    return True


def main():
    apply = '--apply' in sys.argv
    with io.open(ROADMAP, encoding='utf-8', newline='') as f:
        text = f.read()
    sec = text.split('## 13.', 1)[1]
    sha = hashlib.sha256(sec.encode('utf-8')).hexdigest()
    records = parse_sec13(text)
    verify(records, text)
    meta = {'type': 'note', 'id': 'MIGRATION-SEC13', 'date': records[-1]['date'] if records else '01.01.2026',
            'refs': [], 'summary': 'Migrated from ROADMAP_CONSOLIDATED.md §13, sha256=%s, records=%d' % (sha, len(records))}
    records = [meta] + records
    print('dry-run: %d records OK (sha256 §13=%s...)' % (len(records), sha[:12]))
    if not apply:
        print('dry-run only; --apply to write %s' % rj.JOURNAL_FILE)
        return 0
    path = rj.journal_path(ROOT)
    if os.path.exists(path):
        print('journal already exists: %s (skip; remove manually to re-migrate)' % path)
        return 1
    for rec in records:
        rj.append_record(ROOT, rec)
    print('written %d records → %s' % (len(records), path))
    return 0


if __name__ == '__main__':
    sys.exit(main())
