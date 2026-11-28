# -*- coding: utf-8 -*-
"""SKILL-01..04 (R-038..R-041, lane3 SKILL, issue #100): e2e REST /api/skills/* через TestClient
(тот же wiring, что в main.py: local_origin_guard middleware + plugin_router + ALL_ROUTERS,
main.py/nicegui не импортируется — как в tests/test_e2e_api.py).

Сценарии: list/capabilities/metrics read-only; mutating без Origin → 403 origin_required; exec через
gateway (unknown/malformed/replay); CRUD редактора; импорт пакета; индекс.

Запуск: python -m pytest tests/test_skills_api.py -q
"""
import json
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core.plugins import routes as plugin_routes  # noqa: E402
from core.plugins.manager import PluginManager  # noqa: E402
from core.skills import manager as skills_manager_mod  # noqa: E402
from core.skills.manager import SkillManager  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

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


class _LoopbackClient:
    """ASGI-shim: клиент как 127.0.0.1 (см. tests/test_e2e_api.py)."""

    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def _build_app():
    app = FastAPI(title='drmAIcu skills e2e')
    app.middleware('http')(local_origin_guard)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture()
def client(tmp_path):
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
    yield TestClient(_build_app(), base_url='http://localhost:8080')
    skills_manager_mod.set_skill_manager(old_sm)
    plugin_routes.set_manager(old_pm)


# --- read-only ---

def test_list_skills_and_capabilities_and_metrics(client):
    r = client.get('/api/skills')
    assert r.status_code == 200 and r.json()['success'] is True
    assert r.json()['format_version'] == '1.0'
    names = [s['name'] for s in r.json()['skills']]
    assert 'demo-skill' in names
    assert 'metrics' in r.json()
    r = client.get('/api/skills/capabilities')
    caps = {c['id']: c for c in r.json()['capabilities']}
    assert 'demo-skill.read' in caps and caps['demo-skill.read']['target'] == 'demo.read'
    assert caps['demo-skill.write']['policy'] == 'confirm'
    r = client.get('/api/skills/metrics')
    assert r.status_code == 200 and 'skill_execution_latency_p50_ms' in r.json()['metrics']
    r = client.get('/api/skills/demo-skill')
    assert r.json()['skill']['valid'] is True and r.json()['skill']['instructions']
    r = client.get('/api/skills/demo-skill/source')
    assert 'skill.md' in r.json()['files'] and 'tool.schema.json' in r.json()['files']
    r = client.get('/api/skills/missing')
    assert r.status_code == 404 and r.json()['code'] == 'not_found'


# --- origin guard на mutating ---

def test_mutating_skills_api_rejected_without_origin(client):
    r = client.post('/api/skills/exec', json={'capability': 'demo-skill.read', 'params': {'x': 'a'}})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    r = client.post('/api/skills', json={'name': 'x', 'content': 'y', 'schema': '{}'})
    assert r.status_code == 403
    r = client.delete('/api/skills/demo-skill')
    assert r.status_code == 403


# --- exec через gateway ---

def test_exec_read_capability_and_error_codes(client):
    r = client.post('/api/skills/exec', json={'capability': 'demo-skill.read', 'params': {'x': 'hi'}}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['status'] == 'done' and data['result'] == {'echo': {'x': 'hi'}}

    r = client.post('/api/skills/exec', json={'capability': 'nope.nope', 'params': {}}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'unknown_capability'
    r = client.post('/api/skills/exec', json={'capability': 'demo-skill.read', 'params': {'x': 1}}, headers=GOOD_ORIGIN)
    assert r.json()['code'] == 'invalid_params'
    r = client.post('/api/skills/exec', json={'capability': 'BAD', 'params': {}}, headers=GOOD_ORIGIN)
    assert r.json()['code'] == 'invalid_capability_id'


def test_exec_write_confirmation_flow_and_replay(client):
    r = client.post('/api/skills/exec', json={'capability': 'demo-skill.write', 'params': {'x': 'a'}}, headers=GOOD_ORIGIN)
    data = r.json()
    assert data['status'] == 'confirmation_required'
    cid = data['confirmation']['id']
    r = client.post('/api/skills/exec', json={'capability': 'demo-skill.write', 'params': {'x': 'a'},
                                             'confirmation_token': cid}, headers=GOOD_ORIGIN)
    assert r.json()['success'] is True and r.json()['status'] == 'done'
    r = client.post('/api/skills/exec', json={'capability': 'demo-skill.write', 'params': {'x': 'a'},
                                             'confirmation_token': cid}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'confirmation_invalid'


# --- CRUD редактора (R-040) ---

def test_create_validate_preview_update_rollback_delete_flow(client):
    md1 = "---\nname: notes\nversion: 1.0.0\ndescription: d\ncapabilities: [demo.read]\n---\n\n# v1\n"
    schema = '{"type":"object","properties":{}}'
    r = client.post('/api/skills', json={'name': 'notes', 'content': md1, 'schema': schema}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True

    r = client.post('/api/skills', json={'name': 'notes', 'content': md1, 'schema': schema}, headers=GOOD_ORIGIN)
    assert r.json()['code'] == 'already_exists'

    r = client.post('/api/skills', json={'name': '../evil', 'content': md1, 'schema': schema}, headers=GOOD_ORIGIN)
    assert r.status_code == 422 and r.json()['code'] == 'invalid_name'

    r = client.post('/api/skills', json={'name': 'bad', 'content': 'no frontmatter', 'schema': 'no json'}, headers=GOOD_ORIGIN)
    assert r.json()['success'] is False and r.json()['code'] == 'invalid_skill' and r.json()['errors']

    # validate (dry-run) — валидный и невалидный черновик
    r = client.post('/api/skills/notes/validate', json={'content': md1, 'schema': schema}, headers=GOOD_ORIGIN)
    assert r.json()['success'] is True
    r = client.post('/api/skills/notes/validate', json={'content': '---\nbroken\n', 'schema': schema}, headers=GOOD_ORIGIN)
    assert r.json()['success'] is False and r.json()['errors']

    # preview diff
    md2 = "---\nname: notes\nversion: 1.1.0\ndescription: d2\ncapabilities: [demo.read]\n---\n\n# v2\n"
    r = client.post('/api/skills/notes/preview', json={'content': md2}, headers=GOOD_ORIGIN)
    assert r.json()['success'] is True and '# v2' in r.json()['diff'] and '+version: 1.1.0' in r.json()['diff']

    # update + rev-бэкап
    r = client.put('/api/skills/notes', json={'content': md2}, headers=GOOD_ORIGIN)
    assert r.json()['success'] is True and r.json()['skill']['version'] == '1.1.0' and r.json()['rev']

    # невалидный update отклоняется, старая версия на месте
    r = client.put('/api/skills/notes', json={'content': '---\nbroken\n'}, headers=GOOD_ORIGIN)
    assert r.json()['success'] is False and r.json()['code'] == 'invalid_skill'
    assert client.get('/api/skills/notes').json()['skill']['version'] == '1.1.0'

    # rollback к предыдущему rev
    r = client.post('/api/skills/notes/rollback', headers=GOOD_ORIGIN)
    assert r.json()['success'] is True
    assert client.get('/api/skills/notes').json()['skill']['version'] == '1.0.0'

    # delete (с бэкапом)
    r = client.delete('/api/skills/notes', headers=GOOD_ORIGIN)
    assert r.json()['success'] is True
    assert client.get('/api/skills/notes').status_code == 404


# --- индекс и импорт (R-041) ---

def test_index_and_import_package_flow(client, tmp_path):
    r = client.get('/api/skills/index')
    assert r.status_code == 200 and r.json()['success'] is True
    assert 'packages' in r.json()['index']

    pkg = tmp_path / 'pkg' / 'cool-skill'
    pkg.mkdir(parents=True)
    (pkg / 'skill.md').write_text(
        "---\nname: cool-skill\nversion: 2.0.0\ndescription: c\ncapabilities: [demo.read]\n---\n\n# C\n",
        encoding='utf-8')
    (pkg / 'tool.schema.json').write_text('{"type":"object","properties":{}}', encoding='utf-8')

    r = client.post('/api/skills/import', json={'source': str(pkg)}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    entry = r.json()['entry']
    assert set(entry['files']) == {'skill.md', 'tool.schema.json'}
    assert all(len(v) == 64 for v in entry['files'].values())

    idx = client.get('/api/skills/index').json()['index']['packages']
    assert 'cool-skill' in idx and idx['cool-skill']['files'] == entry['files']
    assert client.get('/api/skills/cool-skill').json()['skill']['valid'] is True

    # injection: лишний файл (код) в пакете отклоняется
    (pkg / 'evil.py').write_text('print(1)', encoding='utf-8')
    r = client.post('/api/skills/import', json={'source': str(pkg)}, headers=GOOD_ORIGIN)
    assert r.status_code == 422 and r.json()['code'] == 'injection_rejected'

    # невалидный пакет отклоняется до записи
    (pkg / 'evil.py').unlink()
    (pkg / 'skill.md').write_text('no frontmatter', encoding='utf-8')
    r = client.post('/api/skills/import', json={'source': str(pkg)}, headers=GOOD_ORIGIN)
    assert r.json()['code'] == 'invalid_skill'

    r = client.post('/api/skills/import', json={'source': '/nonexistent-dir'}, headers=GOOD_ORIGIN)
    assert r.json()['code'] == 'invalid_source'
