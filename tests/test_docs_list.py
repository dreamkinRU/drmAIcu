# -*- coding: utf-8 -*-
"""R-168 (v3.19.23): GET /api/docs/list — динамический список MD-документов (корень + docs/) для MD-таба."""
import json
import os

import api.routes_system as rs


def _mk(base, rel, text):
    p = os.path.join(base, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8') as f:
        f.write(text)


def test_docs_list_scans_root_and_docs(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, 'BASE', str(tmp_path))
    _mk(str(tmp_path), 'README.md', '# drmAIcu\n\nLocal-first AI assistant.\n')
    _mk(str(tmp_path), 'NOTES.md', '# Notes\n\nprivate notes\n')
    _mk(str(tmp_path), 'docs/ARCHITECTURE.md', '# Architecture\n\nSystem layers\n## x\n')
    _mk(str(tmp_path), 'docs/ROADMAP.md', '# ROADMAP\n\nold plan\n')
    _mk(str(tmp_path), 'docs/USER_GUIDE.md', 'no h1 here\n\nfirst para\n')
    _mk(str(tmp_path), 'docs/patches/x.json', '{}')  # не .md — игнор
    _mk(str(tmp_path), 'docs/sub/deep.md', '# deep\n')  # подпапка docs/ не входит (is_doc_rel)

    data = json.loads(rs.s_docs_list().body)
    assert data['success'] is True
    names = [d['name'] for d in data['docs']]
    assert names[0] == 'README.md'
    assert set(names) == {'README.md', 'NOTES.md', 'docs/ARCHITECTURE.md', 'docs/ROADMAP.md', 'docs/USER_GUIDE.md'}
    assert data['count'] == len(names)
    # порядок: README первым, затем корневые, затем docs/ по алфавиту
    assert names.index('NOTES.md') < names.index('docs/ARCHITECTURE.md')

    by = {d['name']: d for d in data['docs']}
    assert by['README.md']['title'] == 'drmAIcu'
    assert by['README.md']['description'] == 'Local-first AI assistant.'
    assert by['docs/ARCHITECTURE.md']['title'] == 'Architecture'
    assert by['docs/ARCHITECTURE.md']['description'] == 'System layers'
    assert by['docs/USER_GUIDE.md']['title'] == ''
    assert by['docs/USER_GUIDE.md']['description'] == 'no h1 here'
    # docs/ROADMAP.md помечен deprecated, остальные — нет
    assert by['docs/ROADMAP.md']['deprecated'] is True
    assert by['README.md']['deprecated'] is False


def test_docs_list_empty_base(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, 'BASE', str(tmp_path))
    data = json.loads(rs.s_docs_list().body)
    assert data['success'] is True
    assert data['docs'] == []
    assert data['count'] == 0


def test_docs_list_real_repo_has_readme_first_and_roadmap_deprecated():
    # реальный репозиторий: README.md есть и первый, docs/ROADMAP.md в списке с deprecated=True
    data = json.loads(rs.s_docs_list().body)
    assert data['success'] is True
    names = [d['name'] for d in data['docs']]
    assert 'README.md' in names and names[0] == 'README.md'
    assert 'docs/ROADMAP_CONSOLIDATED.md' in names
    assert 'docs/ROADMAP_ARCHIVE.md' in names
    by = {d['name']: d for d in data['docs']}
    assert by['docs/ROADMAP.md']['deprecated'] is True
    assert by['docs/ROADMAP_CONSOLIDATED.md']['deprecated'] is False
    assert by['docs/ROADMAP_CONSOLIDATED.md']['title'], 'title из H1 обязателен'
