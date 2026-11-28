# -*- coding: utf-8 -*-
"""SKILL-02 (R-039, lane3 SKILL, issue #100): loader & cache, hot-reload, вызов capabilities
<skill>.<cap> ТОЛЬКО через Capability Gateway (core/plugins), без прямых side-effects.

Приёмка: skill_execution_latency_p50 ≤ 200 ms; unknown capability / malformed params / replay
confirmation token → структурная ошибка, не падение.

Запуск: python -m pytest tests/test_skills_loader.py -q
"""
import json
import os
import sys
import time

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core.plugins import routes as plugin_routes  # noqa: E402
from core.plugins.manager import PluginManager  # noqa: E402
from core.skills import manager as skills_manager_mod  # noqa: E402
from core.skills.manager import SkillManager  # noqa: E402

PLUGIN = {
    'id': 'demo', 'name': 'Demo', 'version': '1.0.0', 'description': 't',
    'api_version': '1.0', 'entry_point': 'plugin.py',
    'permissions': ['demo.read', 'demo.write'],
}
PLUGIN_SRC = (
    "def initialize(ctx):\n"
    "    ctx.register_capability('demo.read', 'demo.read', lambda p: {'echo': p}, 'auto')\n"
    "    ctx.register_capability('demo.write', 'demo.write', lambda p: {'written': p}, 'confirm')\n"
    "    return True\n"
)
SKILL_MD = (
    "---\nname: demo-skill\nversion: 1.0.0\ndescription: t\n"
    "capabilities: [demo.read, demo.write]\n---\n\n# T\n"
)
SKILL_SCHEMA = json.dumps({'type': 'object', 'required': ['x'], 'properties': {'x': {'type': 'string'}}})


@pytest.fixture()
def env(tmp_path):
    builtin = tmp_path / 'plugins_builtin' / 'demo'
    builtin.mkdir(parents=True)
    (builtin / 'plugin.json').write_text(json.dumps(PLUGIN), encoding='utf-8')
    (builtin / 'plugin.py').write_text(PLUGIN_SRC, encoding='utf-8')
    pm = PluginManager(base_dir=str(tmp_path), builtin_dir=str(tmp_path / 'plugins_builtin'))
    old_pm = plugin_routes._manager
    plugin_routes.set_manager(pm)
    pm.install('builtin:demo')
    pm.enable('demo')
    pm.permissions_put('demo', [{'permission': 'demo.write', 'granted': True}])

    skills_dir = tmp_path / 'skills'
    sd = skills_dir / 'demo-skill'
    sd.mkdir(parents=True)
    (sd / 'skill.md').write_text(SKILL_MD, encoding='utf-8')
    (sd / 'tool.schema.json').write_text(SKILL_SCHEMA, encoding='utf-8')

    mgr = SkillManager(str(tmp_path), skills_dir=str(skills_dir))
    old_sm = skills_manager_mod._manager
    skills_manager_mod.set_skill_manager(mgr)
    yield mgr, pm, skills_dir
    skills_manager_mod.set_skill_manager(old_sm)
    plugin_routes.set_manager(old_pm)


def test_load_cache_and_capabilities_listing(env):
    mgr, _pm, _d = env
    skills = mgr.list_skills()
    assert len(skills) == 1 and skills[0]['valid'] is True
    caps = {c['id']: c for c in mgr.capabilities()}
    assert set(caps) == {'demo-skill.read', 'demo-skill.write'}
    assert caps['demo-skill.read']['source'] == 'skill:demo-skill'
    assert caps['demo-skill.read']['target'] == 'demo.read'
    assert caps['demo-skill.read']['permission'] == 'demo.read'
    assert caps['demo-skill.read']['policy'] == 'auto'
    assert caps['demo-skill.write']['policy'] == 'confirm'
    assert caps['demo-skill.read']['schema']['type'] == 'object'


def test_hot_reload_on_file_change(env):
    mgr, _pm, skills_dir = env
    before = mgr.get('demo-skill')
    assert 'T' in before.instructions
    p = skills_dir / 'demo-skill' / 'skill.md'
    with open(p, 'a', encoding='utf-8') as f:
        f.write('\n<!-- v2 -->\n')
    os.utime(p, (time.time() + 5, time.time() + 5))
    after = mgr.get('demo-skill')
    assert after.sig != before.sig
    assert 'v2' in after.instructions
    # удаление каталога снимает скилл из cache
    import shutil
    shutil.rmtree(skills_dir / 'demo-skill')
    assert mgr.get('demo-skill') is None


def test_exec_read_capability_auto_via_gateway(env):
    mgr, pm, _d = env
    r = mgr.exec_capability('demo-skill.read', {'x': 'hi'})
    assert r['success'] is True and r['status'] == 'done'
    assert r['result'] == {'echo': {'x': 'hi'}}
    assert r['capability'] == 'demo-skill.read' and r['target'] == 'demo.read'
    rows = pm.activity.read(plugin_id='demo', limit=50)
    assert any(row.get('event') == 'capability_ok' and (row.get('details') or {}).get('capability') == 'demo.read'
               for row in rows)


def test_exec_write_requires_confirmation_and_token_is_single_use(env):
    mgr, _pm, _d = env
    r = mgr.exec_capability('demo-skill.write', {'x': 'a'})
    assert r['success'] is True and r['status'] == 'confirmation_required'
    cid = r['confirmation']['id']
    r2 = mgr.exec_capability('demo-skill.write', {'x': 'a'}, confirmation_token=cid)
    assert r2['success'] is True and r2['status'] == 'done'
    r3 = mgr.exec_capability('demo-skill.write', {'x': 'a'}, confirmation_token=cid)
    assert r3['success'] is False and r3['code'] == 'confirmation_invalid'


def test_exec_unknown_capability_and_malformed_params_are_errors_not_crashes(env):
    mgr, _pm, _d = env
    assert mgr.exec_capability('nope.nope', {})['code'] == 'unknown_capability'
    assert mgr.exec_capability('demo-skill.nope', {'x': 'a'})['code'] == 'unknown_capability'
    r = mgr.exec_capability('demo-skill.read', {'x': 5})
    assert r['code'] == 'invalid_params' and r['errors']
    r = mgr.exec_capability('demo-skill.read', {})
    assert r['code'] == 'invalid_params'
    assert mgr.exec_capability('BAD ID', {})['code'] == 'invalid_capability_id'
    assert mgr.exec_capability('demo-skill.read', 'not-a-dict')['code'] == 'invalid_params'


def test_exec_latency_p50_metric_within_200ms(env):
    mgr, _pm, _d = env
    for i in range(30):
        r = mgr.exec_capability('demo-skill.read', {'x': 'v%d' % i})
        assert r['success'] is True
    m = mgr.metrics()
    assert m['exec_count'] >= 30
    assert m['skill_execution_latency_p50_ms'] is not None
    assert m['skill_execution_latency_p50_ms'] <= 200.0


def test_exec_without_gateway_is_structured_error(tmp_path):
    skills_dir = tmp_path / 'skills'
    sd = skills_dir / 'demo-skill'
    sd.mkdir(parents=True)
    (sd / 'skill.md').write_text(SKILL_MD, encoding='utf-8')
    (sd / 'tool.schema.json').write_text(SKILL_SCHEMA, encoding='utf-8')
    mgr = SkillManager(str(tmp_path), skills_dir=str(skills_dir))
    import core.skills.manager as m
    orig = m._plugin_manager
    m._plugin_manager = lambda: None
    try:
        r = mgr.exec_capability('demo-skill.read', {'x': 'a'})
        assert r['success'] is False and r['code'] == 'gateway_unavailable'
    finally:
        m._plugin_manager = orig
