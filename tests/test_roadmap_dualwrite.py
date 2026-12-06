# -*- coding: utf-8 -*-
"""P2: dual-write релизов — и в §13 md, и в journal.jsonl (shadow-gated, best-effort)."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import roadmap_journal as rj  # noqa: E402
from core.updater import versioning  # noqa: E402
from scripts import sync_version  # noqa: E402


def _tmp_repo(tmp_path):
    (tmp_path / 'docs').mkdir()
    (tmp_path / 'version.py').write_text("VERSION = '4.1.18'\nBASE_SHA = '%s'\nBASE_PATCH = 18\n" % ('a' * 40), encoding='utf-8')
    (tmp_path / 'package.json').write_text('{\n  "version": "4.1.18"\n}\n', encoding='utf-8')
    (tmp_path / 'package-lock.json').write_text('{\n  "version": "4.1.18",\n  "packages": {"": {"version": "4.1.18"}}\n}\n', encoding='utf-8')
    (tmp_path / 'README.md').write_text('# T\n\n**Версия 4.1.18 Vision**\n', encoding='utf-8')
    (tmp_path / 'docs' / 'HANDOFF.md').write_text('# H\n\n**Актуально для:** v4.1.18 Vision\n', encoding='utf-8')
    for rel in ('docs/ARCHITECTURE.md', 'docs/USER_GUIDE.md', 'docs/NEW_FEATURES.md'):
        (tmp_path / rel).write_text('# D\n\n**Версия 4.1.18 Vision**\n', encoding='utf-8')
    (tmp_path / 'docs' / 'ROADMAP_CONSOLIDATED.md').write_text(
        '## 13. Journal\n\n| RELEASE-4.1.18 | 03.12.2026 | прошлый |\n\n| LANE-1 | 01.12.2026 | x |\n', encoding='utf-8')
    return str(tmp_path)


def test_apply_version_dual_writes(tmp_path):
    root = _tmp_repo(tmp_path)
    changed = versioning.apply_version(root, '4.1.19', day='04.12.2026')
    assert 'docs/ROADMAP_CONSOLIDATED.md' in changed
    md = (tmp_path / 'docs' / 'ROADMAP_CONSOLIDATED.md').read_text(encoding='utf-8')
    assert '| RELEASE-4.1.19 | 04.12.2026 |' in md
    recs = rj.read_records(root, rtype='release')
    assert [r['id'] for r in recs] == ['RELEASE-4.1.19']  # journal тоже записан (shadow default)
    assert not sync_version.journal_drift(root, '4.1.19')


def test_dual_write_idempotent(tmp_path):
    root = _tmp_repo(tmp_path)
    versioning.apply_version(root, '4.1.19', day='04.12.2026')
    versioning.journal_append_release_safe(root, '4.1.19', '04.12.2026')
    assert len(rj.read_records(root, rtype='release')) == 1


def test_dual_write_off_when_source_md_no_shadow(tmp_path):
    root = _tmp_repo(tmp_path)
    (tmp_path / 'data' / 'roadmap').mkdir(parents=True)
    import json
    (tmp_path / 'data' / 'roadmap' / 'config.json').write_text(
        json.dumps({'schema_version': 1, 'journal_source': 'md', 'shadow': False}), encoding='utf-8')
    versioning.apply_version(root, '4.1.19', day='04.12.2026')
    assert not os.path.exists(rj.journal_path(root))  # shadow=false → journal не пишется


def test_journal_broken_does_not_break_release(tmp_path):
    root = _tmp_repo(tmp_path)
    (tmp_path / 'data' / 'roadmap').mkdir(parents=True)
    # битый journal (symlink) — apply_version всё равно проходит, md пишется
    (tmp_path / 'outside.jsonl').write_text('', encoding='utf-8')
    os.symlink(str(tmp_path / 'outside.jsonl'), rj.journal_path(root))
    changed = versioning.apply_version(root, '4.1.19', day='04.12.2026')
    assert 'docs/ROADMAP_CONSOLIDATED.md' in changed


def test_cutover_jsonl_skips_md_write(tmp_path):
    root = _tmp_repo(tmp_path)
    import json
    (tmp_path / 'data' / 'roadmap').mkdir(parents=True)
    (tmp_path / 'data' / 'roadmap' / 'config.json').write_text(
        json.dumps({'schema_version': 1, 'journal_source': 'jsonl', 'shadow': False}), encoding='utf-8')
    changed = versioning.apply_version(root, '4.1.19', day='04.12.2026')
    assert 'docs/ROADMAP_CONSOLIDATED.md' not in changed  # md заморожен
    md = (tmp_path / 'docs' / 'ROADMAP_CONSOLIDATED.md').read_text(encoding='utf-8')
    assert 'RELEASE-4.1.19' not in md
    recs = rj.read_records(root, rtype='release')
    assert [r['id'] for r in recs] == ['RELEASE-4.1.19']  # journal — единственный источник


def test_journal_drift_detected(tmp_path):
    root = _tmp_repo(tmp_path)
    versioning.apply_version(root, '4.1.19', day='04.12.2026')
    assert sync_version.journal_drift(root, '4.1.20') != []  # другой version → drift
    # journal-запись без id в md → drift
    rj.append_record(root, {'type': 'note', 'id': 'NOTE-ORPHAN', 'date': '04.12.2026', 'refs': [], 'summary': 'x'})
    assert sync_version.journal_drift(root, '4.1.19') != []
