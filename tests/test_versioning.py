# -*- coding: utf-8 -*-
"""Автоинкремент версии (скилл ui-contracts): patch = BASE_PATCH + коммиты с BASE_SHA,
релизные файлы исключены из счёта; bump атомарный; хук в merge_pr fail-safe."""
import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.updater import versioning  # noqa: E402


def _fake_runner(count_text):
    def run(args, timeout=30):
        assert args[0] == 'rev-list' and '--count' in args
        # релизные файлы обязаны быть в exclude-списке
        assert any(a == ':(exclude)version.py' for a in args)
        assert any(a.startswith(':(exclude)docs/') for a in args)
        return count_text
    return run


def test_compute_auto_version_counts_since_base():
    v = versioning.compute_auto_version(ROOT, git_runner=_fake_runner('3\n'))
    base = versioning.read_base(ROOT)
    major, minor, _ = base[0].split('.')
    assert v == '%s.%s.%d' % (major, minor, base[2] + 3)


def test_compute_auto_version_none_without_base():
    assert versioning.compute_auto_version(ROOT, git_runner=_fake_runner('0\n')) is not None  # в репо якорь есть
    # без BASE_SHA — None
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        with io.open(os.path.join(td, 'version.py'), 'w', encoding='utf-8') as f:
            f.write("VERSION = '4.1.18'\n")
        assert versioning.compute_auto_version(td, git_runner=_fake_runner('5\n')) is None


def test_compute_auto_version_none_on_git_error():
    def bad(args, timeout=30):
        raise RuntimeError('no git')
    assert versioning.compute_auto_version(ROOT, git_runner=bad) is None


def test_apply_version_tmp_repo(tmp_path):
    (tmp_path / 'docs').mkdir()
    (tmp_path / 'version.py').write_text("VERSION = '4.1.18'\nBASE_SHA = '%s'\nBASE_PATCH = 18\n" % ('a' * 40), encoding='utf-8')
    (tmp_path / 'package.json').write_text('{\n  "version": "4.1.18"\n}\n', encoding='utf-8')
    (tmp_path / 'package-lock.json').write_text('{\n  "version": "4.1.18",\n  "packages": {"": {"version": "4.1.18"}}\n}\n', encoding='utf-8')
    (tmp_path / 'README.md').write_text('# T\n\n**Версия 4.1.18 Vision** · x\n\n## S\nВерсия 9.9.9 в теле\n', encoding='utf-8')
    (tmp_path / 'docs' / 'HANDOFF.md').write_text('# H\n\n**Актуально для:** v4.1.18 Vision\n', encoding='utf-8')
    for rel in ('docs/ARCHITECTURE.md', 'docs/USER_GUIDE.md', 'docs/NEW_FEATURES.md'):
        (tmp_path / rel).write_text('# D\n\n**Версия 4.1.18 Vision**\n', encoding='utf-8')
    (tmp_path / 'docs' / 'ROADMAP_CONSOLIDATED.md').write_text(
        '## 13. Journal\n\n| RELEASE-4.1.18 | 03.12.2026 | прошлый |\n\n| LANE-1 | 01.12.2026 | x |\n', encoding='utf-8')
    changed = versioning.apply_version(str(tmp_path), '4.1.19', day='04.12.2026')
    assert 'version.py' in changed and 'docs/ROADMAP_CONSOLIDATED.md' in changed
    assert "VERSION = '4.1.19'" in (tmp_path / 'version.py').read_text(encoding='utf-8')
    assert '"version": "4.1.19"' in (tmp_path / 'package.json').read_text(encoding='utf-8')
    assert 'Версия 4.1.19 Vision' in (tmp_path / 'README.md').read_text(encoding='utf-8')
    assert 'Версия 9.9.9 в теле' in (tmp_path / 'README.md').read_text(encoding='utf-8')  # тело не тронуто
    assert 'Актуально для:** v4.1.19' in (tmp_path / 'docs' / 'HANDOFF.md').read_text(encoding='utf-8')
    roadmap = (tmp_path / 'docs' / 'ROADMAP_CONSOLIDATED.md').read_text(encoding='utf-8')
    assert '| RELEASE-4.1.19 | 04.12.2026 |' in roadmap
    # идемпотентность RELEASE-строки
    _, ch = versioning.roadmap_append_release(roadmap, '4.1.19', '04.12.2026')
    assert not ch


def test_repo_base_anchor_present_and_gates_green():
    version, sha, patch = versioning.read_base(str(ROOT))
    assert re_fullmatch(version) and len(sha) == 40 and patch >= 0
    proc = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'sync_version.py'), '--check'],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def re_fullmatch(v):
    import re
    return re.fullmatch(r'\d+\.\d+\.\d+', v)


def test_merge_pr_autobump_fail_safe(monkeypatch):
    """merge_pr не падает и не делает bump, если git-раннер недоступен (тестовый _git_ok)."""
    import core.updater.manager as mgr
    from core.updater import versioning as v
    monkeypatch.setattr(mgr, '_branch_and_upstream', lambda: ('main', 'origin/main', 'origin', 'main'))
    monkeypatch.setattr(mgr, '_validate_official_remote', lambda remote: None)

    def fake_git(args, timeout=30):
        if args[:2] == ['status', '--porcelain']:
            return ''
        if args[:2] == ['rev-parse', 'FETCH_HEAD']:
            return 'c' * 40
        return ''
    monkeypatch.setattr(mgr, '_git_ok', fake_git)
    monkeypatch.setattr(mgr, '_open_prs', lambda force=False: [{'number': 225, 'title': 't', 'checks': 'green', 'sha': 'c' * 40}])
    monkeypatch.setattr(v, 'compute_auto_version', lambda *a, **k: None)  # git недоступен -> None
    res = mgr.manager.merge_pr(225)
    assert res['success'] and res.get('auto_version') is None
