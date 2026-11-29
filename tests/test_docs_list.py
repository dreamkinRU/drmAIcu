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
    _mk(str(tmp_path), 'docs/HANDOFF.md', '# HANDOFF\n\nпередача работы\n')
    _mk(str(tmp_path), 'docs/AUDIT_X.md', '# Audit X\n\naudit body\n')
    _mk(str(tmp_path), 'docs/RANDOM.md', 'no h1 here\n\nfirst para\n')
    _mk(str(tmp_path), 'docs/patches/x.json', '{}')  # не .md — игнор
    _mk(str(tmp_path), 'docs/sub/deep.md', '# deep\n')  # подпапка docs/ не входит (is_doc_rel)

    data = json.loads(rs.s_docs_list().body)
    assert data['success'] is True
    names = [d['name'] for d in data['docs']]
    assert names[0] == 'README.md'
    assert set(names) == {'README.md', 'NOTES.md', 'docs/ARCHITECTURE.md', 'docs/ROADMAP.md', 'docs/USER_GUIDE.md', 'docs/HANDOFF.md', 'docs/AUDIT_X.md', 'docs/RANDOM.md'}
    # R-169: featured первыми (README, затем HANDOFF), аудиты — в самом конце
    assert names[0] == 'README.md' and names[1] == 'docs/HANDOFF.md'
    assert names[-1] == 'docs/AUDIT_X.md'
    # кураторское описание для featured, авто — для остальных
    by_tmp = {d['name']: d for d in data['docs']}
    assert by_tmp['docs/HANDOFF.md']['description'] == 'Правила передачи работы между агентами'
    assert data['count'] == len(names)
    # порядок: featured (README, HANDOFF, ARCHITECTURE) первыми, затем корневые, затем остальные docs/
    assert names.index('NOTES.md') < names.index('docs/ROADMAP.md')
    assert names.index('docs/HANDOFF.md') < names.index('NOTES.md')

    by = {d['name']: d for d in data['docs']}
    assert by['README.md']['title'] == 'drmAIcu'
    # кураторское описание перекрывает авто (R-169)
    assert by['README.md']['description'] == 'Обзор проекта'
    assert by['docs/ARCHITECTURE.md']['title'] == 'Architecture'
    assert by['docs/ARCHITECTURE.md']['description'] == 'Архитектура системы, эндпоинты, безопасность'
    # файла нет в _MD_LIST_DESC — description из первой непустой строки
    assert by['docs/RANDOM.md']['title'] == ''
    assert by['docs/RANDOM.md']['description'] == 'no h1 here'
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
    # R-169: важные первыми в заданном порядке, аудиты — последние
    featured = ['README.md', 'docs/ROADMAP_CONSOLIDATED.md', 'docs/ROADMAP_ARCHIVE.md', 'docs/HANDOFF.md',
                'docs/ARCHITECTURE.md', 'docs/USER_GUIDE.md', 'docs/CHANGELOG.md', 'docs/NEW_FEATURES.md']
    assert names[:len(featured)] == featured, names[:10]
    audits = [n for n in names if n.startswith('docs/AUDIT_')]
    assert audits and names[-len(audits):] == audits, 'аудиты должны быть в конце списка'
    # кураторские описания
    assert by['docs/HANDOFF.md']['description'] == 'Правила передачи работы между агентами'
    assert by['docs/VOICE.md']['description'] == 'Голосовой интерфейс (STT/TTS)'
    assert by['docs/AUDIT_MCP.md']['description'].startswith('Аудит MCP')
