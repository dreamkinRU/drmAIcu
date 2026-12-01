# -*- coding: utf-8 -*-
"""lane58 WAVE-10 · R-181 (issue #232): Marketplace v2 — verify/rollback_pack поверх signing (R-062/R-063),
install/update flow со single-use review-token (как R-146), витрина (packs), REST-эндпоинты.

Fail closed: update без token → review_token_required; повтор/чужой token → review_token_invalid;
rollback несуществующего → not_found; verify_installed сверяет sha256 файлов на диске с index.

Запуск: python -m pytest tests/test_lane58_marketplace_v2.py -q
"""
import json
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

MD = ("---\nname: {name}\nversion: {version}\ndescription: d\nauthor: tester\n"
      "capabilities: [demo.read]\n---\n\n# {name} v{version}\n")
SCHEMA = '{"type":"object","properties":{}}'


def _pkg(tmp_path, name, version='1.0.0'):
    p = tmp_path / 'pkg' / ('%s-%s' % (name, version))
    p.mkdir(parents=True, exist_ok=True)
    (p / 'skill.md').write_text(MD.format(name=name, version=version), encoding='utf-8')
    (p / 'tool.schema.json').write_text(SCHEMA, encoding='utf-8')
    return str(p)


def _stub_sandbox(monkeypatch, hashes):
    """sandbox ok; hash per path (content hash пакета)."""
    mod = types.ModuleType('core.sandbox')
    mod.verify_package = lambda p: {'ok': True, 'reason': 'ok', 'signer': 'sb',
                                    'hash': hashes.get(os.path.realpath(str(p)))}
    monkeypatch.setitem(sys.modules, 'core.sandbox', mod)
    return mod


@pytest.fixture()
def env(tmp_path, monkeypatch):
    mgr = SkillManager(str(tmp_path), skills_dir=str(tmp_path / 'skills'))
    mp = Marketplace(str(tmp_path))
    old_sm = skills_manager_mod._manager
    old_mp = mkt_mod._marketplace
    skills_manager_mod.set_skill_manager(mgr)
    set_marketplace(mp)
    yield SimpleNamespace(tmp=tmp_path, mgr=mgr, mp=mp, monkeypatch=monkeypatch)
    skills_manager_mod.set_skill_manager(old_sm)
    set_marketplace(old_mp)


def _signed(env, name, version='1.0.0', key='local-dev'):
    src = _pkg(env.tmp, name, version)
    s = env.mp.sign_package(src, key)
    assert s['success'], s
    return src, s


def _sandbox_for(env, monkeypatch, *signed):
    hashes = {os.path.realpath(src): s['hash'] for src, s in signed}
    _stub_sandbox(monkeypatch, hashes)


# --------------------------------------------------------------- (b) preview + review-token install/update

def test_preview_install_issues_single_use_token(env):
    src, s = _signed(env, 'alpha')
    _sandbox_for(env, env.monkeypatch, (src, s))
    p = env.mp.preview_install(src, mgr=env.mgr)
    assert p['success'] is True and p['package_id'] == 'alpha@1.0.0'
    assert p['update'] is False and isinstance(p['review_token'], str) and p['review_token']
    assert p['review_token_ttl'] == 900 and p['signer'] == 'local-dev'
    assert p['checks']['manifest']['ok'] is True and p['checks']['sandbox']['ok'] is True


def test_preview_install_fail_closed_unsigned(env):
    src = _pkg(env.tmp, 'unsigned')
    p = env.mp.preview_install(src, mgr=env.mgr)
    assert p['success'] is False and p['code'] == 'missing_manifest'


def test_install_with_review_token_and_reuse_rejected(env):
    src, s = _signed(env, 'alpha')
    _sandbox_for(env, env.monkeypatch, (src, s))
    p = env.mp.preview_install(src, mgr=env.mgr)
    r = env.mp.install_package(src, mgr=env.mgr, review_token=p['review_token'])
    assert r['success'] is True and r['reviewed'] is True and r['update'] is False
    assert env.mgr.get('alpha') is not None
    # single-use: повторное использование того же token → отказ
    r2 = env.mp.install_package(src, mgr=env.mgr, review_token=p['review_token'])
    assert r2['success'] is False and r2['code'] == 'review_token_invalid'


def test_update_requires_review_token_then_succeeds(env):
    src1, s1 = _signed(env, 'alpha', '1.0.0')
    _sandbox_for(env, env.monkeypatch, (src1, s1))
    assert env.mp.install_package(src1, mgr=env.mgr)['success'] is True
    src2, s2 = _signed(env, 'alpha', '2.0.0')
    _sandbox_for(env, env.monkeypatch, (src1, s1), (src2, s2))
    # update без token → fail closed
    r_no = env.mp.install_package(src2, mgr=env.mgr)
    assert r_no['success'] is False and r_no['code'] == 'review_token_required' and r_no.get('update') is True
    # update с token → успех, diff в preview
    p = env.mp.preview_install(src2, mgr=env.mgr)
    assert p['success'] is True and p['update'] is True and '2.0.0' in (p['diff'] or '')
    r = env.mp.install_package(src2, mgr=env.mgr, review_token=p['review_token'])
    assert r['success'] is True and r['update'] is True and r['version'] == '2.0.0'
    events = [e['event'] for e in env.mp.chain('alpha@2.0.0')]
    assert 'update' in events


def test_review_token_bound_to_source_and_hash(env):
    src, s = _signed(env, 'alpha')
    _sandbox_for(env, env.monkeypatch, (src, s))
    p = env.mp.preview_install(src, mgr=env.mgr)
    other, _s2 = _signed(env, 'beta')
    r = env.mp.install_package(other, mgr=env.mgr, review_token=p['review_token'])
    assert r['success'] is False and r['code'] == 'review_token_invalid'


# --------------------------------------------------------------- (a) verify_installed / packs / rollback_pack

def test_verify_installed_ok_and_tamper_detected(env):
    src, s = _signed(env, 'alpha')
    _sandbox_for(env, env.monkeypatch, (src, s))
    assert env.mp.install_package(src, mgr=env.mgr)['success'] is True
    v = env.mp.verify_installed('alpha@1.0.0', mgr=env.mgr)
    assert v['success'] is True and v['ok'] is True and v['installed'] is True
    assert v['revoked'] is False and v['mismatches'] == {}
    # tamper файла на диске → mismatch, ok=False
    sp = env.mgr.skill_path('alpha')
    with open(os.path.join(sp, 'skill.md'), 'a', encoding='utf-8') as f:
        f.write('tampered\n')
    v2 = env.mp.verify_installed('alpha', mgr=env.mgr)  # по имени тоже резолвится
    assert v2['ok'] is False and 'skill.md' in v2['mismatches']


def test_verify_installed_not_found_and_revoked(env):
    r = env.mp.verify_installed('ghost@1.0.0', mgr=env.mgr)
    assert r['success'] is False and r['code'] == 'not_found'
    src, s = _signed(env, 'alpha')
    _sandbox_for(env, env.monkeypatch, (src, s))
    assert env.mp.install_package(src, mgr=env.mgr)['success'] is True
    env.mp.revoke('alpha@1.0.0', reason='x')
    # после revoke пакет вне index → not_found; verify по revoked-имени недоступен из index
    r2 = env.mp.verify_installed('alpha@1.0.0', mgr=env.mgr)
    assert r2['success'] is False and r2['code'] == 'not_found'


def test_packs_lists_backups_after_update(env):
    src1, s1 = _signed(env, 'alpha', '1.0.0')
    _sandbox_for(env, env.monkeypatch, (src1, s1))
    assert env.mp.install_package(src1, mgr=env.mgr)['success'] is True
    src2, s2 = _signed(env, 'alpha', '2.0.0')
    _sandbox_for(env, env.monkeypatch, (src1, s1), (src2, s2))
    p = env.mp.preview_install(src2, mgr=env.mgr)
    assert env.mp.install_package(src2, mgr=env.mgr, review_token=p['review_token'])['success'] is True
    pk = env.mp.packs(mgr=env.mgr)
    assert pk['success'] is True
    entry = next(x for x in pk['packs'] if x['package_id'] == 'alpha@2.0.0')
    assert entry['installed'] is True and entry['version'] == '2.0.0'
    assert len(entry['backups']) >= 1  # rev-бэкап v1.0.0


def test_rollback_pack_restores_previous_rev(env):
    src1, s1 = _signed(env, 'alpha', '1.0.0')
    _sandbox_for(env, env.monkeypatch, (src1, s1))
    assert env.mp.install_package(src1, mgr=env.mgr)['success'] is True
    src2, s2 = _signed(env, 'alpha', '2.0.0')
    _sandbox_for(env, env.monkeypatch, (src1, s1), (src2, s2))
    p = env.mp.preview_install(src2, mgr=env.mgr)
    assert env.mp.install_package(src2, mgr=env.mgr, review_token=p['review_token'])['success'] is True
    rb = env.mp.rollback_pack('alpha@2.0.0', mgr=env.mgr)
    assert rb['success'] is True and rb['restored_rev']
    assert rb['verify']['ok'] is True
    md = open(os.path.join(env.mgr.skill_path('alpha'), 'skill.md'), encoding='utf-8').read()
    assert 'v1.0.0' in md and 'v2.0.0' not in md
    events = [e['event'] for e in env.mp.chain('alpha@2.0.0')]
    assert 'rollback' in events
    # index помечен rolled_back
    mraw = json.loads(open(env.mp.index_path, encoding='utf-8').read())
    assert mraw['data']['packages']['alpha@2.0.0']['rolled_back']['rev'] == rb['restored_rev']


def test_rollback_pack_fail_closed(env):
    r = env.mp.rollback_pack('ghost@1.0.0', mgr=env.mgr)
    assert r['success'] is False and r['code'] == 'not_found'
    src, s = _signed(env, 'alpha')
    _sandbox_for(env, env.monkeypatch, (src, s))
    # sign без install → в index нет → not_found; установим, но удалим backups
    assert env.mp.install_package(src, mgr=env.mgr)['success'] is True
    import shutil
    shutil.rmtree(os.path.join(env.mgr.skills_dir, '.backups', 'alpha'), ignore_errors=True)
    r2 = env.mp.rollback_pack('alpha@1.0.0', mgr=env.mgr)
    assert r2['success'] is False and r2['code'] == 'no_backup'


# --------------------------------------------------------------- REST API (origin-guard SEC-01)

@pytest.fixture()
def api_env(tmp_path, monkeypatch):
    mgr = SkillManager(str(tmp_path), skills_dir=str(tmp_path / 'skills'))
    mp = Marketplace(str(tmp_path))
    old_sm = skills_manager_mod._manager
    old_mp = mkt_mod._marketplace
    skills_manager_mod.set_skill_manager(mgr)
    set_marketplace(mp)
    app = FastAPI()
    app.middleware('http')(local_origin_guard)
    for router in ALL_ROUTERS:
        app.include_router(router)
    client = TestClient(app, base_url='http://localhost:8080')
    yield SimpleNamespace(tmp=tmp_path, mgr=mgr, mp=mp, client=client, monkeypatch=monkeypatch)
    skills_manager_mod.set_skill_manager(old_sm)
    set_marketplace(old_mp)


def test_api_preview_install_verify_rollback_flow(api_env):
    env = api_env
    src, s = _signed(env, 'gamma')
    _sandbox_for(env, env.monkeypatch, (src, s))
    c = env.client
    # mutating без Origin → отклонено guard-ом
    r0 = c.post('/api/skills/marketplace/install/preview', json={'path': src})
    assert r0.status_code in (401, 403)
    r = c.post('/api/skills/marketplace/install/preview', json={'path': src}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    tok = r.json()['review_token']
    r2 = c.post('/api/skills/marketplace/install', json={'path': src, 'review_token': tok}, headers=GOOD_ORIGIN)
    assert r2.status_code == 200 and r2.json()['success'] is True and r2.json()['reviewed'] is True
    # single-use через API
    r3 = c.post('/api/skills/marketplace/install', json={'path': src, 'review_token': tok}, headers=GOOD_ORIGIN)
    assert r3.status_code == 422 and r3.json()['code'] == 'review_token_invalid'
    # read-only: packs + installed
    pk = c.get('/api/skills/marketplace/packs')
    assert pk.status_code == 200 and any(p['package_id'] == 'gamma@1.0.0' for p in pk.json()['packs'])
    vi = c.get('/api/skills/marketplace/installed/gamma@1.0.0')
    assert vi.status_code == 200 and vi.json()['ok'] is True
    # rollback (нужен backup — сделаем update v2)
    src2, s2 = _signed(env, 'gamma', '2.0.0')
    _sandbox_for(env, env.monkeypatch, (src, s), (src2, s2))
    pv = c.post('/api/skills/marketplace/install/preview', json={'path': src2}, headers=GOOD_ORIGIN).json()
    ru = c.post('/api/skills/marketplace/install', json={'path': src2, 'review_token': pv['review_token']},
                headers=GOOD_ORIGIN)
    assert ru.status_code == 200 and ru.json()['update'] is True
    rb = c.post('/api/skills/marketplace/rollback', json={'package_id': 'gamma@2.0.0'}, headers=GOOD_ORIGIN)
    assert rb.status_code == 200 and rb.json()['success'] is True
    assert rb.json()['verify']['ok'] is True
    # rollback без Origin → guard
    rb0 = c.post('/api/skills/marketplace/rollback', json={'package_id': 'gamma@2.0.0'})
    assert rb0.status_code in (401, 403)


def test_api_update_without_token_422(api_env):
    env = api_env
    src, s = _signed(env, 'delta')
    _sandbox_for(env, env.monkeypatch, (src, s))
    c = env.client
    assert c.post('/api/skills/marketplace/install', json={'path': src}, headers=GOOD_ORIGIN).status_code == 200
    src2, s2 = _signed(env, 'delta', '2.0.0')
    _sandbox_for(env, env.monkeypatch, (src, s), (src2, s2))
    r = c.post('/api/skills/marketplace/install', json={'path': src2}, headers=GOOD_ORIGIN)
    assert r.status_code == 422 and r.json()['code'] == 'review_token_required'
