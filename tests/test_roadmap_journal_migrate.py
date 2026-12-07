# -*- coding: utf-8 -*-
"""P1: миграция §13 → journal.jsonl (scripts/migrate_sec13_to_journal.py), golden на реальном файле."""
import io
import os
from pathlib import Path

import pytest

from core import roadmap_journal as rj
from scripts.migrate_sec13_to_journal import parse_sec13, verify, row_to_record

ROOT = Path(__file__).resolve().parent.parent


def _roadmap_text():
    # P4 cutover: §13 в ROADMAP_CONSOLIDATED.md заморожена; живой журнал — docs/ROADMAP_JOURNAL.md.
    # parse_sec13/sec13_lines ожидают заголовок '## 13.', поэтому подставляем его поверх таблицы журнала.
    journal = io.open(ROOT / 'docs' / 'ROADMAP_JOURNAL.md', encoding='utf-8', newline='').read()
    # MIGRATION-SEC13 уже есть в рендере (писался при cutover) — убираем, чтобы не было двойного счёта.
    journal = '\n'.join(ln for ln in journal.split('\n') if not ln.startswith('| MIGRATION-SEC13 |'))
    return '## 13. Journal (rendered)\n\n' + journal


def test_sec13_parses_and_verifies_on_real_file():
    text = _roadmap_text()
    records = parse_sec13(text)
    assert len(records) >= 30
    assert verify(records, text) is True
    lanes = [r for r in records if r['type'] == 'lane']
    assert len(lanes) >= 30
    releases = [r for r in records if r['type'] == 'release']
    assert any(r['id'].startswith('RELEASE-') for r in releases)
    for r in lanes:
        assert r['refs'], 'lane без refs: %s' % r['id']
        assert any(x.startswith(('issue #', 'PR #', 'R-', 'vibe/')) for x in r['refs'])


def test_release_record_matches_version():
    import re
    version = re.search(r"^VERSION\s*=\s*['\"]([^'\"]+)['\"]",
                        io.open(ROOT / 'version.py', encoding='utf-8', newline='').read(), re.M).group(1)
    records = parse_sec13(_roadmap_text())
    rel = [r for r in records if r['id'] == 'RELEASE-%s' % version]
    assert rel, 'нет RELEASE-%s в §13' % version


def test_row_to_record_types_and_date_norm():
    rec = row_to_record(['LANE-X', '27–28.11.2026', 'текст issue #5 PR #6 R-001 `vibe/lane-x`'])
    assert rec['type'] == 'lane' and rec['date'] == '27.11.2026'
    assert 'issue #5' in rec['refs'] and 'PR #6' in rec['refs'] and 'R-001' in rec['refs']
    rec = row_to_record(['RELEASE-4.1.89', '06.12.2026', 'релиз'])
    assert rec['type'] == 'release' and rec['version'] == '4.1.89'
    rec = row_to_record(['BASE-3193', '27.11.2026', 'база'])
    assert rec['type'] == 'note'
    with pytest.raises(ValueError):
        row_to_record(['LANE-BAD', 'нет даты', 'x'])


def test_migrate_dry_run_and_apply(tmp_path, monkeypatch):
    import scripts.migrate_sec13_to_journal as mig
    text = _roadmap_text()
    monkeypatch.setattr(mig, 'ROADMAP', str(tmp_path / 'docs' / 'ROADMAP_CONSOLIDATED.md'))
    monkeypatch.setattr(mig, 'ROOT', str(tmp_path))
    (tmp_path / 'docs').mkdir()
    (tmp_path / 'docs' / 'ROADMAP_CONSOLIDATED.md').write_text(text, encoding='utf-8')
    assert mig.main() == 0  # dry-run
    assert not os.path.exists(rj.journal_path(str(tmp_path)))
    import sys
    monkeypatch.setattr(sys, 'argv', ['migrate', '--apply'])
    assert mig.main() == 0
    recs = rj.read_records(str(tmp_path))
    assert recs[0]['id'] == 'MIGRATION-SEC13'
    assert len(recs) == len(parse_sec13(text)) + 1
    # повторный apply — отказ (файл существует)
    assert mig.main() == 1
