# -*- coding: utf-8 -*-
"""SKILL-04 (R-041, lane3 SKILL, issue #100): локальный индекс пакетов навыков (data/skills/index.json)
и импорт: импорт = diff rev/validate + sha256 в манифесте индекса; injection отключен (только skill.md +
tool.schema.json, никаких links, код не исполняется); без публикации v1.0 (ADR-07) — только локальный индекс.

Запуск: python -m pytest tests/test_skills_index.py -q
"""
import json
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core.skills.manager import INDEX_OWNER, INDEX_SCHEMA_VERSION, SkillManager  # noqa: E402

GOOD_MD = "---\nname: {name}\nversion: 1.0.0\ndescription: d\ncapabilities: [demo.read]\n---\n\n# {name}\n"
GOOD_SCHEMA = '{"type":"object","properties":{}}'


def _pkg(tmp_path, name, md=None, schema=GOOD_SCHEMA, extra=None):
    p = tmp_path / 'pkg' / name
    p.mkdir(parents=True, exist_ok=True)
    (p / 'skill.md').write_text(md or GOOD_MD.format(name=name), encoding='utf-8')
    (p / 'tool.schema.json').write_text(schema, encoding='utf-8')
    for fn, content in (extra or {}).items():
        (p / fn).write_text(content, encoding='utf-8')
    return str(p)


@pytest.fixture()
def mgr(tmp_path):
    return SkillManager(str(tmp_path), skills_dir=str(tmp_path / 'skills'))


def test_import_records_sha256_in_index_envelope(mgr, tmp_path):
    src = _pkg(tmp_path, 'alpha')
    r = mgr.import_package(src)
    assert r['success'] is True and r['name'] == 'alpha'
    assert set(r['entry']['files']) == {'skill.md', 'tool.schema.json'}
    assert all(len(v) == 64 for v in r['entry']['files'].values())
    raw = json.loads(open(mgr.index_path, encoding='utf-8').read())
    assert raw['owner'] == INDEX_OWNER and raw['schema_version'] == INDEX_SCHEMA_VERSION
    assert raw['data']['packages']['alpha']['version'] == '1.0.0'
    # повторный импорт существующего имени даёт diff rev против установленного
    src2 = _pkg(tmp_path, 'alpha', md=GOOD_MD.format(name='alpha').replace('# alpha', '# alpha v2'))
    r2 = mgr.import_package(src2)
    assert r2['success'] is True and '# alpha v2' in r2['diff']
    assert mgr.get('alpha').valid


def test_import_rejects_injection_files_and_links(mgr, tmp_path):
    src = _pkg(tmp_path, 'evil', extra={'evil.py': 'print(1)', 'notes.txt': 'x'})
    r = mgr.import_package(src)
    assert r['success'] is False and r['code'] == 'injection_rejected'
    assert mgr.get('evil') is None
    src2 = _pkg(tmp_path, 'linkpkg')
    link = tmp_path / 'pkg' / 'linkpkg' / 'linked.md'
    os.symlink(os.path.join(src2, 'skill.md'), link)
    r = mgr.import_package(src2)
    assert r['success'] is False and r['code'] == 'injection_rejected'


def test_import_validates_before_any_write(mgr, tmp_path):
    src = _pkg(tmp_path, 'broken', md='no frontmatter here')
    r = mgr.import_package(src)
    assert r['success'] is False and r['code'] == 'invalid_skill' and r['errors']
    assert mgr.get('broken') is None
    assert not os.path.exists(os.path.join(str(mgr.skills_dir), '.staging', 'broken'))


def test_index_fail_closed_on_unknown_schema(mgr):
    with open(mgr.index_path, 'w', encoding='utf-8') as f:
        json.dump({'owner': 'x', 'schema_version': 999, 'data': {'packages': {}}}, f)
    r = mgr.index()
    assert r['success'] is False and r['code'] == 'index_unavailable'


def test_index_missing_is_empty_not_error(mgr):
    r = mgr.index()
    assert r['success'] is True and r['index']['packages'] == {}


def test_no_publication_surface(mgr):
    """ADR-07: v1.0 — только локальный индекс, никаких remote/marketplace-эндпоинтов."""
    import api.routes_skills as rs
    paths = {route.path for route in rs.router.routes}
    assert not any('marketplace' in p or 'publish' in p or 'remote' in p for p in paths)
    assert '/api/skills/index' in paths and '/api/skills/import' in paths
