#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Единственный способ поднять версию drmAIcu (скилл ui-contracts, правило 4).

    python scripts/sync_version.py 4.1.19        # ручной bump
    python scripts/sync_version.py --auto         # автоинкремент: patch = BASE_PATCH + коммиты с BASE_SHA
    python scripts/sync_version.py --check        # CI-режим: exit 1 при дрейфе, ничего не меняет

Логика — в core/updater/versioning.py (её же вызывает merge_pr после merge и до push).
Обновляет атомарно: version.py, package.json, package-lock.json, бейджи 5 доков (R-175),
append-only RELEASE-строку в docs/ROADMAP_CONSOLIDATED.md §13 (R-180).
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core.updater import versioning  # noqa: E402

# обратная совместимость для tests/test_sync_version.py
current_version = lambda: versioning.read_base(ROOT)[0]
bump_doc_header = versioning.bump_doc_header
roadmap_append_release = versioning.roadmap_append_release


def apply(new_version):
    changed = versioning.apply_version(ROOT, new_version)
    print('ok: version %s, changed: %s' % (new_version, ', '.join(changed)))


def auto():
    new_version = versioning.compute_auto_version(ROOT)
    if not new_version:
        print('auto: BASE_SHA unavailable or git error — bump skipped (safe)')
        return 0
    cur = versioning.read_base(ROOT)[0]
    if new_version == cur:
        print('ok: version already current (%s), no new commits since BASE_SHA' % cur)
        return 0
    apply(new_version)
    return 0


def journal_drift(root, v):
    """P2 shadow-check: если journal.jsonl существует — RELEASE-<v> обязан быть и в нём,
    и каждый journal-id обязан существовать в §13 md (pre-cutover инвариант эквивалентности)."""
    import os as _os
    from core import roadmap_journal as rj
    drift = []
    jpath = _os.path.join(root, rj.JOURNAL_FILE)
    if not _os.path.exists(jpath):
        return drift
    if not rj.has_record(root, 'RELEASE-%s' % v):
        drift.append(rj.JOURNAL_FILE + ' (shadow: нет RELEASE-%s)' % v)
    # P4 cutover: md-сторона сравнения — §13, если она живая, иначе рендер docs/ROADMAP_JOURNAL.md.
    md_ids = {r['id'] for r in rj.records_from_roadmap_md(root)}
    for rec in rj.read_records(root):
        if rec.get('id') not in md_ids:
            drift.append('%s: id %s нет в md-журнале' % (rj.JOURNAL_FILE, rec.get('id')))
            break
    return drift


def check():
    v = versioning.read_base(ROOT)[0]
    drift = []
    for rel in ('package.json', 'package-lock.json'):
        if ('"version": "%s"' % v) not in versioning._read(ROOT, rel):
            drift.append(rel)
    for rel in versioning.DOC_PATHS:
        head = '\n'.join(versioning._header_lines(versioning._read(ROOT, rel)))
        if v not in head:
            drift.append(rel)
    # P4 cutover: RELEASE-строка живёт в активном источнике журнала — journal.jsonl или md (§13 / ROADMAP_JOURNAL.md).
    from core import roadmap_journal as rj
    ids = set()
    if os.path.exists(rj.journal_path(ROOT)):
        ids |= {r['id'] for r in rj.read_records(ROOT)}
    ids |= {r['id'] for r in rj.records_from_roadmap_md(ROOT)}
    if 'RELEASE-%s' % v not in ids:
        drift.append('journal (RELEASE-%s)' % v)
    drift += journal_drift(ROOT, v)
    if drift:
        print('DRIFT: %s not in sync with version.py=%s; run: python scripts/sync_version.py --auto' % (', '.join(drift), v))
        return 1
    print('ok: version.py=%s in sync with all doc badges and ROADMAP sec13' % v)
    return 0


if __name__ == '__main__':
    if len(sys.argv) == 2 and sys.argv[1] == '--check':
        sys.exit(check())
    if len(sys.argv) == 2 and sys.argv[1] == '--auto':
        sys.exit(auto())
    if len(sys.argv) == 2 and re.fullmatch(r'\d+\.\d+\.\d+', sys.argv[1]):
        apply(sys.argv[1])
        sys.exit(0)
    raise SystemExit(__doc__)
