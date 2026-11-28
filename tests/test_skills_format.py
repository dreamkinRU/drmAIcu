# -*- coding: utf-8 -*-
"""SKILL-01 (R-038, lane3 SKILL, issue #100): формат навыка = data/skills/<name>/skill.md (frontmatter
+ инструкции) + tool.schema.json; schema validation при load; Python-плагины — отдельным слоем (ADR-11),
скиллы не исполняют код и не подмешиваются в plugin-каталог.

Запуск: python -m pytest tests/test_skills_format.py -q
"""
import json
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core.skills.manager import SkillManager  # noqa: E402
from core.skills.models import SKILL_FORMAT_VERSION, dump_frontmatter, parse_frontmatter, validate_meta  # noqa: E402
from core.skills.schema import validate_params, validate_schema  # noqa: E402

GOOD_MD = (
    "---\n"
    "name: demo\n"
    "version: 1.0.0\n"
    "description: Demo skill\n"
    "author: tester\n"
    "capabilities: [repos.status, repos.log]\n"
    "---\n"
    "\n"
    "# Demo\n\nИнструкции.\n"
)
GOOD_SCHEMA = json.dumps({
    'type': 'object',
    'required': ['path'],
    'properties': {'path': {'type': 'string', 'minLength': 1, 'maxLength': 512}},
})


def _write_skill(root, name, md=GOOD_MD, schema=GOOD_SCHEMA):
    d = os.path.join(root, 'skills', name)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, 'skill.md'), 'w', encoding='utf-8') as f:
        f.write(md)
    with open(os.path.join(d, 'tool.schema.json'), 'w', encoding='utf-8') as f:
        f.write(schema)
    return d


# --- frontmatter ---

def test_frontmatter_inline_and_block_lists_parse():
    meta, body, errors = parse_frontmatter(GOOD_MD)
    assert not errors, errors
    assert meta['name'] == 'demo' and meta['version'] == '1.0.0'
    assert meta['capabilities'] == ['repos.status', 'repos.log']
    assert '# Demo' in body
    block = GOOD_MD.replace('capabilities: [repos.status, repos.log]', 'capabilities:\n  - repos.status\n  - repos.log')
    meta2, _b, errors2 = parse_frontmatter(block)
    assert not errors2 and meta2['capabilities'] == ['repos.status', 'repos.log']


def test_frontmatter_rejects_garbage_and_duplicates():
    _meta, _body, errors = parse_frontmatter('no frontmatter at all')
    assert errors
    bad = "---\nname: demo\nname: other\n---\n"
    _m, _b, errors = parse_frontmatter(bad)
    assert any('duplicate' in e for e in errors)
    bad2 = "---\nname: demo\nunknown_key: x\n---\n"
    _m, _b, errors = parse_frontmatter(bad2)
    assert any('unknown key' in e for e in errors)
    bad3 = "---\nname: demo\n  indented: x\n---\n"
    _m, _b, errors = parse_frontmatter(bad3)
    assert any('indentation' in e for e in errors)


def test_frontmatter_roundtrip():
    meta, body, errors = parse_frontmatter(GOOD_MD)
    assert not errors
    text = dump_frontmatter(meta) + body
    meta2, body2, errors2 = parse_frontmatter(text)
    assert not errors2
    assert meta2 == meta and body2 == body.lstrip('\n')


def test_validate_meta_requires_name_version_description_capabilities():
    assert validate_meta({'name': 'demo', 'version': '1.0.0', 'description': 'd', 'capabilities': ['repos.status']}) == []
    assert any('name' in e for e in validate_meta({'name': 'Bad Name', 'version': '1.0.0', 'description': 'd', 'capabilities': ['repos.status']}))
    assert any('version' in e for e in validate_meta({'name': 'demo', 'version': '1.0', 'description': 'd', 'capabilities': ['repos.status']}))
    assert any('description' in e for e in validate_meta({'name': 'demo', 'version': '1.0.0', 'capabilities': ['repos.status']}))
    assert any('capabilities' in e for e in validate_meta({'name': 'demo', 'version': '1.0.0', 'description': 'd'}))
    assert any('directory' in e for e in validate_meta(
        {'name': 'other', 'version': '1.0.0', 'description': 'd', 'capabilities': ['repos.status']}, dir_name='demo'))
    assert any('collision' in e for e in validate_meta(
        {'name': 'demo', 'version': '1.0.0', 'description': 'd', 'capabilities': ['repos.status', 'agent.status']}))


# --- schema ---

def test_validate_schema_accepts_subset_and_rejects_garbage():
    assert validate_schema(json.loads(GOOD_SCHEMA)) == []
    assert any('type' in e for e in validate_schema({'type': 'string'}))
    assert any('unsupported type' in e for e in validate_schema({'type': 'object', 'properties': {'x': {'type': 'wat'}}}))
    assert any('unknown' in e for e in validate_schema({'type': 'object', 'properties': {'x': {'bogus': 1}}}))
    assert any('required' in e for e in validate_schema({'type': 'object', 'required': ['nope'], 'properties': {}}))
    assert validate_schema('not a dict') != []


def test_validate_params_subset():
    schema = json.loads(GOOD_SCHEMA)
    assert validate_params(schema, {'path': '/tmp'}) == []
    assert any('missing required' in e for e in validate_params(schema, {}))
    assert any('type' in e for e in validate_params(schema, {'path': 5}))
    assert any('at most' in e for e in validate_params(schema, {'path': 'x' * 600}))
    assert validate_params(None, {'any': 'thing'}) == []
    assert validate_params(schema, 'not a dict') != []


# --- manager load / seed ---

def test_seed_skill_repo_status_is_valid(tmp_path):
    mgr = SkillManager(BASE)
    rec = mgr.get('repo-status')
    assert rec is not None and rec.valid, rec.errors
    assert rec.meta['format_version'] if 'format_version' in rec.meta else True
    ids = [c['id'] for c in rec.public()['capabilities']]
    assert ids == ['repo-status.status', 'repo-status.log', 'repo-status.sync_preview']
    assert SKILL_FORMAT_VERSION == '1.0'


def test_invalid_skill_reports_errors_not_crash(tmp_path):
    _write_skill(str(tmp_path), 'broken', md="---\nname: broken\nversion: nope\n---\n", schema='{bad json')
    _write_skill(str(tmp_path), 'nopy', md=GOOD_MD.replace('name: demo', 'name: nopy'), schema=GOOD_SCHEMA)
    # "python" файл в каталоге скилла игнорируется загрузчиком (код не исполняется)
    with open(os.path.join(str(tmp_path), 'skills', 'nopy', 'evil.py'), 'w', encoding='utf-8') as f:
        f.write('import os\n')
    mgr = SkillManager(str(tmp_path), skills_dir=os.path.join(str(tmp_path), 'skills'))
    skills = {s['name']: s for s in mgr.list_skills()}
    assert skills['broken']['valid'] is False and skills['broken']['errors']
    assert skills['nopy']['valid'] is True
    # каталог со skill.md, но без tool.schema.json — невалиден
    d = os.path.join(str(tmp_path), 'skills', 'noschema')
    os.makedirs(d)
    with open(os.path.join(d, 'skill.md'), 'w', encoding='utf-8') as f:
        f.write(GOOD_MD.replace('name: demo', 'name: noschema'))
    mgr2 = SkillManager(str(tmp_path), skills_dir=os.path.join(str(tmp_path), 'skills'))
    assert any(not s['valid'] for s in mgr2.list_skills() if s['name'] == 'noschema')


def test_python_plugins_not_mixed_into_skills(tmp_path):
    """ADR-11: skills — не плагины; loader не исполняет .py и не читает plugin.json как skill."""
    d = _write_skill(str(tmp_path), 'demo')
    with open(os.path.join(d, 'plugin.json'), 'w', encoding='utf-8') as f:
        json.dump({'id': 'demo'}, f)
    mgr = SkillManager(str(tmp_path), skills_dir=os.path.join(str(tmp_path), 'skills'))
    rec = mgr.get('demo')
    assert rec is not None and rec.valid
    assert set(rec.files) == {'skill.md', 'tool.schema.json'}


def test_skill_name_traversal_rejected(tmp_path):
    mgr = SkillManager(str(tmp_path), skills_dir=os.path.join(str(tmp_path), 'skills'))
    for bad in ('../evil', 'a/b', 'UPPER', '', '.hidden'):
        with pytest.raises(ValueError):
            mgr.skill_path(bad)
