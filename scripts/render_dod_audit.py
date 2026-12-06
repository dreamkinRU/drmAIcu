# -*- coding: utf-8 -*-
"""P8 (вариант A): генерация матрицы покрытия lane в docs/DOD_AUDIT.md из журнала.

Переписывает только секцию '## Матрица по lane' (между заголовком и следующим '## ').
Источник: data/roadmap/journal.jsonl (post-cutover) или §13 ROADMAP_CONSOLIDATED.md.
Запуск: python scripts/render_dod_audit.py
"""
import io
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import roadmap_journal as rj

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOD = os.path.join(ROOT, 'docs', 'DOD_AUDIT.md')
SECTION = '## Матрица по lane'


def _cells(rec):
    refs = rec.get('refs', [])
    issue = next((r.split('#')[-1] for r in refs if r.lower().startswith('issue #')), '—')
    pr = next((r.split('#')[-1] for r in refs if r.lower().startswith('pr #')), '—')
    rids = ', '.join(r for r in refs if re.match(r'R-\d{3}$', r)) or '—'
    return rec.get('id', ''), rec.get('date', ''), issue, pr, rids


def render_matrix(records):
    lines = [SECTION + ' (§13 journals / journal.jsonl, сгенерировано)',
             '',
             '| Lane | Дата | Issue | PR | R-IDs | Тесты |',
             '|---|---|---|---|---|---|']
    for rec in records:
        if rec.get('type') != 'lane':
            continue
        lane, date, issue, pr, rids = _cells(rec)
        lines.append('| %s | %s | %s | %s | %s | — |' % (lane, date, issue, pr, rids))
    return '\n'.join(lines) + '\n'


def main():
    records = rj.recent_records(ROOT, limit=10 ** 9) if os.path.exists(rj.journal_path(ROOT)) else rj.records_from_roadmap_md(ROOT)
    with io.open(DOD, encoding='utf-8', newline='') as f:
        text = f.read()
    assert SECTION in text, 'DOD_AUDIT.md: нет секции матрицы'
    head, rest = text.split(SECTION, 1)
    nxt = re.search(r'^## ', rest, re.M)
    tail = rest[nxt.start():] if nxt else ''
    new = head + render_matrix(records) + ('\n' + tail if tail else '')
    if not new.endswith('\n'):
        new += '\n'
    with io.open(DOD, 'w', encoding='utf-8', newline='') as f:
        f.write(new)
    lanes = sum(1 for r in records if r.get('type') == 'lane')
    print('DOD_AUDIT matrix regenerated: %d lane records' % lanes)
    return 0


if __name__ == '__main__':
    sys.exit(main())
