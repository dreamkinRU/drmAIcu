# -*- coding: utf-8 -*-
"""Исполняемые гейты (gate: во frontmatter data/skills/*/skill.md) — tests для scripts/skill_gate.py.

Каждый тест поднимает временный git-репо (tmp_path), кладёт туда data/skills/<name>/skill.md
с gate-секцией и гоняет scripts/skill_gate.py subprocess'ом (--root <tmp>), проверяя exit code и вывод.
Стиль изоляции как в test_skills_contract_v2.py (tmp_path, без реального репо).

Запуск: python -m pytest tests/test_skill_gate.py -q
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
GATE = ROOT / 'scripts' / 'skill_gate.py'

UI_SKILL = """---
name: ui-contracts
version: 1.0.0
description: test skill with gate
author: test
capabilities: [agent.context.read]
gate:
  - scope: [src/**/*.tsx]
    checks: [i18n-only, testid-on-interactive, version-sync]
    ci: frontend
---

# ui-contracts
"""

MD_SKILL = """---
name: images-inline
version: 1.0.0
description: test md gate
author: test
capabilities: [files.read]
gate:
  - scope: [docs/**/*.md, README.md]
    checks: [md-app-served-images]
    ci: docs-only
---

# images-inline
"""

REPO_SKILL = """---
name: repo-status
version: 1.0.0
description: test repo gate
author: test
capabilities: [repos.status]
gate:
  - scope: ['*']
    checks: [branch-not-main, clean-worktree, no-divergence]
    ci: full
---

# repo-status
"""


def _git(repo, *args):
    r = subprocess.run(['git', '-C', str(repo)] + list(args), capture_output=True, text=True)
    assert r.returncode == 0, 'git %s: %s' % (' '.join(args), r.stderr)
    return r.stdout.strip()


def _write(repo, rel, text):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding='utf-8')


def _make_skill(repo, skill_md):
    _write(repo, 'data/skills/test-skill/skill.md', skill_md)


def _init_repo(tmp_path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    _git(repo, 'init', '-b', 'main')
    _git(repo, 'config', 'user.email', 'test@example.com')
    _git(repo, 'config', 'user.name', 'test')
    _write(repo, 'README.md', '# test\n')
    _git(repo, 'add', '-A')
    _git(repo, 'commit', '-m', 'init')
    return repo


def _run_gate(repo, *extra):
    return subprocess.run(
        [sys.executable, str(GATE), '--root', str(repo), '--base', 'HEAD~1', *extra],
        capture_output=True, text=True, cwd=str(repo))


@pytest.fixture
def repo(tmp_path):
    return _init_repo(tmp_path)


def test_clean_tsx_passes(repo):
    _make_skill(repo, UI_SKILL)
    _write(repo, 'src/App.tsx', "const x = t('app.title')\n")
    _git(repo, 'add', '-A')
    _git(repo, 'commit', '-m', 'feat')
    r = _run_gate(repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'GATE OK' in r.stdout


def test_hardcoded_ru_fails(repo):
    _make_skill(repo, UI_SKILL)
    _write(repo, 'src/App.tsx', 'export const B = () => <div>Нажми меня</div>\n')
    _git(repo, 'add', '-A')
    _git(repo, 'commit', '-m', 'bad')
    r = _run_gate(repo)
    assert r.returncode == 1
    assert 'GATE FAIL test-skill i18n-only src/App.tsx:1' in r.stdout


def test_allowlist_suppresses(repo):
    _make_skill(repo, UI_SKILL)
    _write(repo, 'data/skills/test-skill/gate-allowlist.txt', 'i18n-only src/App.tsx\n')
    _write(repo, 'src/App.tsx', 'export const B = () => <div>Нажми</div>\n')
    _git(repo, 'add', '-A')
    _git(repo, 'commit', '-m', 'bad-but-allowed')
    r = _run_gate(repo)
    assert r.returncode == 0, r.stdout


def test_interactive_without_testid_fails(repo):
    _make_skill(repo, UI_SKILL)
    _write(repo, 'src/App.tsx', "const x = t('a')\nexport const B = () => <button onClick={f}>OK</button>\n")
    _git(repo, 'add', '-A')
    _git(repo, 'commit', '-m', 'bad')
    r = _run_gate(repo)
    assert r.returncode == 1
    assert 'testid-on-interactive' in r.stdout


def test_version_sync_requires_docs(repo):
    _make_skill(repo, UI_SKILL)
    _write(repo, 'version.py', "VERSION = '9.9.9'\n")
    _git(repo, 'add', '-A')
    _git(repo, 'commit', '-m', 'bump')
    r = _run_gate(repo)
    assert r.returncode == 1
    assert 'version-sync' in r.stdout


def test_md_abs_path_image_fails(repo):
    _make_skill(repo, MD_SKILL)
    _write(repo, 'docs/x.md', '![pic](/home/user/pic.png)\n')
    _git(repo, 'add', '-A')
    _git(repo, 'commit', '-m', 'doc')
    r = _run_gate(repo)
    assert r.returncode == 1
    assert 'md-app-served-images' in r.stdout


def test_md_app_served_image_passes(repo):
    _make_skill(repo, MD_SKILL)
    _write(repo, 'docs/x.md', '![shot](/api/screen/shot)\n[ext](https://example.com/a.png)\n')
    _git(repo, 'add', '-A')
    _git(repo, 'commit', '-m', 'doc')
    r = _run_gate(repo)
    assert r.returncode == 0, r.stdout


def test_repo_check_branch_not_main(repo):
    _make_skill(repo, REPO_SKILL)
    _write(repo, 'a.txt', 'x\n')
    _git(repo, 'add', '-A')
    _git(repo, 'commit', '-m', 'direct on main')
    r = _run_gate(repo)
    assert r.returncode == 1
    assert 'branch-not-main' in r.stdout


def test_repo_check_feature_branch_passes(repo):
    _make_skill(repo, REPO_SKILL)
    _git(repo, 'checkout', '-b', 'feature/x')
    _write(repo, 'a.txt', 'x\n')
    _git(repo, 'add', '-A')
    _git(repo, 'commit', '-m', 'work')
    r = _run_gate(repo)
    assert r.returncode == 0, r.stdout


def test_report_json_written(repo, tmp_path):
    _make_skill(repo, UI_SKILL)
    _write(repo, 'src/App.tsx', 'export const B = () => <div>Нажми</div>\n')
    _git(repo, 'add', '-A')
    _git(repo, 'commit', '-m', 'bad')
    report = tmp_path / 'gate-report.json'
    r = _run_gate(repo, '--report', str(report))
    assert r.returncode == 1
    data = json.loads(report.read_text(encoding='utf-8'))
    assert data['ok'] is False
    assert data['violations'][0]['check'] == 'i18n-only'


def test_gate_frontmatter_parses_and_validates():
    import importlib.util
    spec = importlib.util.spec_from_file_location('m', str(ROOT / 'core' / 'skills' / 'models.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    meta, _body, errs = m.parse_frontmatter(UI_SKILL)
    assert not errs, errs
    gate = meta['gate']
    assert gate == [{'scope': ['src/**/*.tsx'],
                     'checks': ['i18n-only', 'testid-on-interactive', 'version-sync'],
                     'ci': 'frontend'}]
    assert m.validate_gate(gate) == []
    assert m.validate_gate([{'scope': []}]) != []
    assert m.validate_gate([{'scope': ['src/**'], 'checks': ['Bad Check']}]) != []
    assert m.validate_gate([{'scope': ['src/**'], 'checks': ['x'], 'ci': 'nope'}]) != []
    rt = m.parse_frontmatter(m.dump_frontmatter(meta) + '\nbody\n')[0]
    assert rt['gate'] == gate
