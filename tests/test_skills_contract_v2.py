# -*- coding: utf-8 -*-
"""SKILL-02 contract v2 (R-074, lane12 SKILL2, issue #127): контракт скилла v2 — ID, версия,
класс доступа READ/WRITE/CRITICAL, schema-validated params; валидация при загрузке fail closed;
миграция/обратная совместимость с v1-скиллами; регистрация в Gateway как capability (единый exec).

Запуск: python -m pytest tests/test_skills_contract_v2.py -q
"""
import json
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core.plugins import routes as plugin_routes  # noqa: E402
from core.plugins.manager import PluginManager  # noqa: E402
from core.skills import contract_v2  # noqa: E402
from core.skills import manager as skills_manager_mod  # noqa: E402
from core.skills.manager import SkillManager  # noqa: E402
from core.skills.models import dump_frontmatter, parse_frontmatter  # noqa: E402

V2_MD = (
    "---\nname: file-ops\nversion: 2.0.0\ncontract: \"2.0\"\ndescription: d\nauthor: t\naccess: READ\n"
    "capabilities:\n"
    "  - target: files.read\n"
    "  - target: files.search\n"
    "  - target: files.write\n    access: WRITE\n"
    "  - target: files.delete\n    access: CRITICAL\n"
    "---\n\n# file-ops\n"
)
V2_SCHEMA = json.dumps({'type': 'object', 'properties': {'path': {'type': 'string'}}})
V1_MD = "---\nname: repo-status\nversion: 1.0.0\ndescription: d\ncapabilities: [demo.read]\n---\n\n# v1\n"


@pytest.fixture()
def env(tmp_path):
    builtin = tmp_path / 'plugins_builtin' / 'demo'
    builtin.mkdir(parents=True)
    (builtin / 'plugin.json').write_text(json.dumps({
        'id': 'demo', 'name': 'Demo', 'version': '1.0.0', 'description': 't',
        'api_version': '1.0', 'entry_point': 'plugin.py', 'permissions': ['demo.read'],
    }), encoding='utf-8')
    (builtin / 'plugin.py').write_text(
        "def initialize(ctx):\n"
        "    ctx.register_capability('demo.read', 'demo.read', lambda p: {'echo': p}, 'auto')\n"
        "    return True\n", encoding='utf-8')
    pm = PluginManager(base_dir=str(tmp_path), builtin_dir=str(tmp_path / 'plugins_builtin'))
    old_pm = plugin_routes._manager
    plugin_routes.set_manager(pm)
    pm.install('builtin:demo')
    pm.enable('demo')

    skills_dir = tmp_path / 'skills'
    sd = skills_dir / 'file-ops'
    sd.mkdir(parents=True)
    (sd / 'skill.md').write_text(V2_MD, encoding='utf-8')
    (sd / 'tool.schema.json').write_text(V2_SCHEMA, encoding='utf-8')
    v1 = skills_dir / 'repo-status'
    v1.mkdir(parents=True)
    (v1 / 'skill.md').write_text(V1_MD, encoding='utf-8')
    (v1 / 'tool.schema.json').write_text('{"type":"object","properties":{}}', encoding='utf-8')

    mgr = SkillManager(str(tmp_path), skills_dir=str(skills_dir))
    old_sm = skills_manager_mod._manager
    skills_manager_mod.set_skill_manager(mgr)
    yield mgr, pm, tmp_path
    skills_manager_mod.set_skill_manager(old_sm)
    plugin_routes.set_manager(old_pm)


# --------------------------------------------------------------- parsing / validation

def test_v2_meta_parses_mapping_entries_and_validates():
    meta, _body, errs = parse_frontmatter(V2_MD)
    assert errs == []
    assert meta['contract'] == '2.0' and meta['access'] == 'READ'
    assert meta['capabilities'][2] == {'target': 'files.write', 'access': 'WRITE'}
    assert meta['capabilities'][3] == {'target': 'files.delete', 'access': 'CRITICAL'}
    assert contract_v2.validate_contract(meta, 'file-ops') == []
    assert contract_v2.contract_version_of(meta) == '2.0'


def test_v2_fail_closed_on_bad_access_contract_and_unknown_files_cap():
    meta, _, _ = parse_frontmatter(V2_MD)
    bad = dict(meta, access='SUPER')
    assert any('invalid skill access class' in e for e in contract_v2.validate_contract(bad, 'file-ops'))
    bad = dict(meta, contract='3.0')
    assert any('unsupported contract version' in e for e in contract_v2.validate_contract(bad, 'file-ops'))
    bad = dict(meta, capabilities=[{'target': 'files.nope', 'access': 'READ'}])
    assert any('unknown file capability' in e for e in contract_v2.validate_contract(bad, 'file-ops'))
    bad = dict(meta, capabilities=[{'target': 'files.delete', 'access': 'READ'}])
    assert any('must declare access CRITICAL' in e for e in contract_v2.validate_contract(bad, 'file-ops'))
    bad = dict(meta)
    del bad['access']
    bad['capabilities'] = ['files.read']
    assert any('no access class' in e for e in contract_v2.validate_contract(bad, 'file-ops'))


def test_v1_backward_compatible_and_migration_roundtrip():
    meta, _, errs = parse_frontmatter(V1_MD)
    assert errs == []
    assert contract_v2.contract_version_of(meta) == '1.0'
    assert contract_v2.validate_contract(meta, 'repo-status') == []
    mig = contract_v2.migrate_v1_to_v2(meta)
    assert mig['contract'] == '2.0' and mig['access'] == 'READ'
    assert mig['capabilities'] == [{'target': 'demo.read', 'access': 'READ'}]
    assert contract_v2.validate_contract(mig, 'repo-status') == []
    meta2, _, errs2 = parse_frontmatter(dump_frontmatter(mig))
    assert errs2 == [] and meta2['capabilities'] == mig['capabilities']


def test_access_resolution_and_policy():
    assert contract_v2.resolve_access('WRITE', 'critical') == 'CRITICAL'
    assert contract_v2.resolve_access(None, 'read') == 'READ'
    assert contract_v2.resolve_access('CRITICAL', None) == 'CRITICAL'
    assert contract_v2.policy_for_access('WRITE') == 'confirm'
    assert contract_v2.policy_for_access('CRITICAL') == 'critical'
    assert contract_v2.policy_for_access('READ') == 'auto'


# --------------------------------------------------------------- manager load (fail closed at load)

def test_manager_loads_v2_and_v1_with_contract_fields(env):
    mgr, _pm, _tmp = env
    skills = {s['name']: s for s in mgr.list_skills()}
    assert skills['file-ops']['valid'] is True
    assert skills['file-ops']['contract_version'] == '2.0'
    assert skills['file-ops']['access'] == 'READ'
    acc = {c['id']: c['access'] for c in skills['file-ops']['capabilities']}
    assert acc == {'file-ops.read': 'READ', 'file-ops.search': 'READ',
                   'file-ops.write': 'WRITE', 'file-ops.delete': 'CRITICAL'}
    assert skills['repo-status']['contract_version'] == '1.0'
    caps = {c['id']: c for c in mgr.capabilities()}
    assert caps['file-ops.write']['access'] == 'WRITE'
    assert caps['file-ops.delete']['contract_version'] == '2.0'
    assert caps['repo-status.read']['access'] == 'READ'  # v1: резолв из permission level gateway


def test_manager_invalid_v2_skill_is_invalid_and_not_executed(env):
    mgr, _pm, tmp = env
    bad = tmp / 'skills' / 'bad-v2'
    bad.mkdir()
    (bad / 'skill.md').write_text(V2_MD.replace('name: file-ops', 'name: bad-v2')
                                  .replace('access: CRITICAL', 'access: READ'), encoding='utf-8')
    (bad / 'tool.schema.json').write_text(V2_SCHEMA, encoding='utf-8')
    mgr.reload()
    rec = mgr.get('bad-v2')
    assert rec is not None and rec.valid is False
    assert any('must declare access CRITICAL' in e for e in rec.errors)
    r = mgr.exec_capability('bad-v2.delete', {'path': 'x'})
    assert r['success'] is False and r['code'] == 'unknown_capability'


def test_exec_files_cap_through_gateway_confirmation(env):
    mgr, pm, tmp = env
    (tmp / 'notes').mkdir()
    (tmp / 'notes' / 'a.txt').write_text('hello\n', encoding='utf-8')
    # READ — без токена
    r = mgr.exec_capability('file-ops.read', {'path': 'notes/a.txt'})
    assert r['success'] is True and r['result']['content'].replace('\r\n', '\n') == 'hello\n' and r['access'] == 'READ'
    # WRITE — без токена → confirmation_required (single-use token gateway)
    r = mgr.exec_capability('file-ops.write', {'path': 'notes/b.txt', 'content': 'x'})
    assert r['success'] is False and r['code'] == 'confirmation_required' and r['access'] == 'WRITE'
    tok = r['confirmation']['id']
    assert pm.confirmations.peek(tok) is not None
    # replay/неверный контекст → confirmation_invalid
    r = mgr.exec_capability('file-ops.write', {'path': 'notes/b.txt', 'content': 'y'},
                            confirmation_token=tok)
    assert r['success'] is False and r['code'] == 'confirmation_invalid'
    # валидный token (params-hash совпадает) → запись
    r = mgr.exec_capability('file-ops.write', {'path': 'notes/b.txt', 'content': 'x'},
                            confirmation_token=tok)
    assert r['success'] is True and (tmp / 'notes' / 'b.txt').read_text(encoding='utf-8') == 'x'
    # replay → confirmation_invalid
    r = mgr.exec_capability('file-ops.write', {'path': 'notes/b.txt', 'content': 'x'},
                            confirmation_token=tok)
    assert r['success'] is False and r['code'] == 'confirmation_invalid'
    # schema-validated params: нет path → invalid_params по schema? schema допускает пустой объект;
    # но files.write без path → invalid_params из fileskill
    r = mgr.exec_capability('file-ops.write', {})
    assert r['code'] == 'confirmation_required'  # token создаётся на params={} — затем op падает invalid_params
    tok2 = r['confirmation']['id']
    r = mgr.exec_capability('file-ops.write', {}, confirmation_token=tok2)
    assert r['success'] is False and r['code'] == 'invalid_params'


def test_unsigned_local_write_of_file_skill_requires_marketplace(env):
    mgr, _pm, tmp = env
    pkg = tmp / 'pkg' / 'evil-files'
    pkg.mkdir(parents=True)
    (pkg / 'skill.md').write_text(V2_MD.replace('name: file-ops', 'name: evil-files'), encoding='utf-8')
    (pkg / 'tool.schema.json').write_text(V2_SCHEMA, encoding='utf-8')
    r = mgr.import_package(str(pkg))
    assert r['success'] is False and r['code'] == 'marketplace_required'
    r = mgr.create_skill('local-files', V2_MD.replace('name: file-ops', 'name: local-files'), V2_SCHEMA)
    assert r['success'] is False and r['code'] == 'marketplace_required'
    r = mgr.update_skill('file-ops', content=V2_MD)  # апдейт существующего file-skill локально — тоже запрещён
    assert r['success'] is False and r['code'] == 'marketplace_required'
    # signed=True (marketplace после rev/validate) — принимается
    r = mgr.import_package(str(pkg), signed=True)
    assert r['success'] is True and r['name'] == 'evil-files'
    assert mgr.get('evil-files').valid is True
