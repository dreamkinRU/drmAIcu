# -*- coding: utf-8 -*-
"""lane58 R-181 (issue #232, волна 10, часть a): rollback_pack поверх signing —
core/skills/marketplace.py: list_package_backups / rollback_package (fail closed),
REST GET /api/skills/marketplace/backups/{package_id} + POST /api/skills/marketplace/rollback
(origin-guard SEC-01), audit rollback_package.

Запуск: python -m pytest tests/test_lane58_marketplace_rollback.py -q
"""
import os
import sys
import types
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core.skills import manager as skills_manager_mod  # noqa: E402
from core.skills import marketplace as mkt_mod  # noqa: E402
from core.skills.manager import SkillManager  # noqa: E402
from core.skills.marketplace import Marketplace, set_marketplace  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

MD_TMPL = "---\nname: {name}\nversion: {version}\ndescription: d\nauthor: tester\ncapabilities: [demo.read]\n---\n\n# {name} v{version}\n"
GOOD_SCHEMA = '{"type":"object","properties":{}}'


def _pkg(tmp_path, sub, name, version):
    p = tmp_path / 'pkg' / sub
    p.mkdir(parents=True, exist_ok=True)
    (p / 'skill.md').write_text(MD_TMPL.format(name=name, version=version), encoding='utf-8')
    (p / 'tool.schema.json').write_text(GOOD_SCHEMA, encoding='utf-8')
    return str(p)


def _stub_sandbox(monkeypatch, result=None):
    mod = types.ModuleType('core.sandbox')
    mod.verify_package = lambda p: dict(result or {'ok': True, 'reason': 'ok', 'signer': 'sb'})
    monkeypatch.setitem(sys.modules, 'core.sandbox', mod)
    return mod


def _skill_md(env, name):
    p = os.path.join(str(env.tmp), 'skills', name, 'skill.md')
    with open(p, encoding='utf-8') as f:
        return f.read()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    mgr = SkillManager(str(tmp_path), skills_dir=str(tmp_path / 'skills'))
    mp = Marketplace(str(tmp_path))
    old_sm = skills_manager_mod._manager
    old_mp = mkt_mod._marketplace
    skills_manager_mod.set_skill_manager(mgr)
    set_marketplace(mp)
    _stub_sandbox(monkeypatch)
    yield SimpleNamespace(tmp=tmp_path, mgr=mgr, mp=mp)
    skills_manager_mod.set_skill_manager(old_sm)
    set_marketplace(old_mp)


def _install(env, sub, name, version):
    src = _pkg(env.tmp, sub, name, version)
    s = env.mp.sign_package(src, 'local-dev')
    assert s['success'] is True
    pv = env.mp.preview_install(src)
    assert pv['success'] is True, pv
    r = env.mp.install_package(src, review_token=pv.get('review_token'))
    assert r['success'] is True, r
    return src, r


# --------------------------------------------------------------- unit: rollback_package

def test_rollback_restores_previous_version(env):
    _install(env, 'v1', 'alpha', '1.0.0')
    assert 'v1.0.0' in _skill_md(env, 'alpha')
    _install(env, 'v2', 'alpha', '2.0.0')
    assert 'v2.0.0' in _skill_md(env, 'alpha')
    r = env.mp.rollback_package('alpha', reason='bad update')
    assert r['success'] is True and r['name'] == 'alpha'
    assert r['restored_rev']
    assert 'v1.0.0' in _skill_md(env, 'alpha')
    entry = env.mp.list()['marketplace']['packages']['alpha@2.0.0']
    assert entry['rolled_back']['from_package'] == 'alpha@2.0.0'
    assert entry['rolled_back']['reason'] == 'bad update'
    events = [e['event'] for e in env.mp.audit_tail(50)]
    assert 'rollback_package' in events


def test_rollback_by_exact_package_id(env):
    _install(env, 'v1', 'beta', '1.0.0')
    _install(env, 'v2', 'beta', '2.0.0')
    r = env.mp.rollback_package('beta@2.0.0')
    assert r['success'] is True and r['package_id'] == 'beta@2.0.0'
    assert 'v1.0.0' in _skill_md(env, 'beta')


def test_rollback_not_found(env):
    r = env.mp.rollback_package('nope@9.9.9')
    assert r['success'] is False and r['code'] == 'not_found'
    r = env.mp.rollback_package('')
    assert r['success'] is False and r['code'] == 'invalid_package_id'


def test_rollback_no_backup_fail_closed(env):
    _install(env, 'v1', 'fresh', '1.0.0')
    r = env.mp.rollback_package('fresh@1.0.0')
    assert r['success'] is False and r['code'] == 'no_backup'
    # skill на месте, index не тронут
    assert 'v1.0.0' in _skill_md(env, 'fresh')
    assert 'rolled_back' not in env.mp.list()['marketplace']['packages']['fresh@1.0.0']


def test_rollback_revoked_rejected(env):
    _install(env, 'v1', 'gamma', '1.0.0')
    rv = env.mp.revoke('gamma@1.0.0')
    assert rv['success'] is True
    r = env.mp.rollback_package('gamma@1.0.0')
    assert r['success'] is False and r['code'] == 'revoked'


def test_list_package_backups_readonly(env):
    _install(env, 'v1', 'delta', '1.0.0')
    r = env.mp.list_package_backups('delta@1.0.0')
    assert r['success'] is True and r['name'] == 'delta' and r['backups'] == []
    _install(env, 'v2', 'delta', '2.0.0')
    r = env.mp.list_package_backups('delta')
    assert r['success'] is True and len(r['backups']) == 1
    r = env.mp.list_package_backups('nope@1.0.0')
    assert r['success'] is False and r['code'] == 'not_found'


# --------------------------------------------------------------- REST e2e (origin-guard)

class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def _build_app():
    app = FastAPI(title='drmAIcu lane58 rollback e2e')
    app.middleware('http')(local_origin_guard)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture()
def client(env):
    return TestClient(_build_app(), base_url='http://localhost:8080')


def test_api_rollback_requires_origin(client, env):
    r = client.post('/api/skills/marketplace/rollback', json={'package_id': 'alpha@1.0.0'})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'


def test_api_rollback_flow(client, env):
    src1 = _pkg(env.tmp, 'v1', 'eps', '1.0.0')
    src2 = _pkg(env.tmp, 'v2', 'eps', '2.0.0')
    for src in (src1, src2):
        r = client.post('/api/skills/marketplace/sign', json={'path': src, 'key_id': 'local-dev'},
                        headers=GOOD_ORIGIN)
        assert r.status_code == 200 and r.json()['success'] is True
        pv = client.post('/api/skills/marketplace/install/preview', json={'path': src}, headers=GOOD_ORIGIN)
        assert pv.status_code == 200 and pv.json()['success'] is True
        r = client.post('/api/skills/marketplace/install',
                        json={'path': src, 'review_token': pv.json().get('review_token')},
                        headers=GOOD_ORIGIN)
        assert r.status_code == 200 and r.json()['success'] is True
    assert 'v2.0.0' in _skill_md(env, 'eps')
    r = client.get('/api/skills/marketplace/backups/eps@2.0.0')
    assert r.status_code == 200 and r.json()['success'] is True and len(r.json()['backups']) == 1
    r = client.post('/api/skills/marketplace/rollback', json={'package_id': 'eps@2.0.0'},
                    headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    assert r.json()['restored_rev']
    assert 'v1.0.0' in _skill_md(env, 'eps')
    r = client.get('/api/skills/marketplace')
    entry = r.json()['marketplace']['packages']['eps@2.0.0']
    assert entry['rolled_back']['from_package'] == 'eps@2.0.0'
    r = client.post('/api/skills/marketplace/rollback', json={'package_id': 'nope@9.9.9'},
                    headers=GOOD_ORIGIN)
    assert r.status_code == 404 and r.json()['code'] == 'not_found'
    r = client.get('/api/skills/marketplace/backups/nope@9.9.9')
    assert r.status_code == 404 and r.json()['code'] == 'not_found'
