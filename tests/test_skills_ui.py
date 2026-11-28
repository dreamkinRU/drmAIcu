# -*- coding: utf-8 -*-
"""SKILL-03/01 (R-040/R-038, lane3 SKILL, issue #100): UI-контракты и регистрация (source-level, как
tests/test_repos_ui*.py): SkillsTab.tsx, регистрация таба в App.tsx + TabId в types/index.ts, кнопка в
Header.tsx, роутер в api/__init__.py (ALL_ROUTERS), seed-скилл и docs/SKILLS.md.

Запуск: python -m pytest tests/test_skills_ui.py -q
"""
import io
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    return io.open(os.path.join(ROOT, rel), encoding='utf-8', newline='').read()


def test_skills_tab_component_contract():
    src = _read('src/components/tabs/SkillsTab.tsx')
    for token in ('Preview diff', 'Откат', 'Валидация', 'tool.schema.json', 'skill.md', 'capabilities', 'exec'):
        assert token in src, f'SkillsTab.tsx: нет {token!r}'


def test_skills_service_uses_api_skills_endpoints():
    src = _read('src/services/skills.ts')
    for ep in ('/api/skills', '/api/skills/capabilities', '/api/skills/exec', '/api/skills/import', '/rollback', '/preview'):
        assert ep in src, f'services/skills.ts: нет {ep!r}'


def test_app_registers_skills_tab_and_type():
    app = _read('src/App.tsx')
    assert "activeTab === 'skills'" in app and 'SkillsTab' in app and 'useSkills' in app
    types = _read('src/types/index.ts')
    assert "| 'skills'" in types
    assert 'SkillInfo' in types and 'SkillCapabilityInfo' in types
    header = _read('src/components/layout/Header.tsx')
    assert "setActiveTab('skills')" in header


def test_skills_router_in_all_routers():
    init = _read('api/__init__.py')
    assert 'skills_router' in init and 'routes_skills' in init
    assert 'skills_router' in init.split('ALL_ROUTERS = ')[1]
    main = _read('main.py')
    assert 'ALL_ROUTERS' in main  # main.py монтирует роутеры сам, отдельная строка не нужна


def test_seed_skill_and_docs_present():
    md = _read('data/skills/repo-status/skill.md')
    assert md.startswith('---')
    assert 'name: repo-status' in md and 'capabilities:' in md
    schema = _read('data/skills/repo-status/tool.schema.json')
    assert '"type": "object"' in schema
    skills_doc = _read('docs/SKILLS.md')
    assert skills_doc.split('\n', 1)[0].startswith('# ')
    assert skills_doc.endswith('\n')
    for token in ('skill.md', 'tool.schema.json', '<skill>.<cap>', '/api/skills', 'index.json', 'ADR-11', 'ADR-07'):
        assert token in skills_doc, f'docs/SKILLS.md: нет {token!r}'


def test_skills_runtime_paths_gitignored_but_seed_tracked():
    gi = _read('.gitignore')
    assert 'data/skills/index.json' in gi and 'data/skills/.staging/' in gi and 'data/skills/.backups/' in gi
    assert os.path.isfile(os.path.join(ROOT, 'data/skills/repo-status/skill.md'))
