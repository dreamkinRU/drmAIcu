# -*- coding: utf-8 -*-
"""MKT-01/MKT-02 (R-062/R-063, lane8 MKT, issue #119): локальный маркетплейс пакетов навыков
с подписью — sign/verify/install/revoke, fail closed без валидной подписи, revocation,
provenance-цепочка + аудит, sandbox-контракт lane5 (lazy `core.sandbox.verify_package`,
fail closed если модуль недоступен), e2e REST /api/skills/marketplace/* (origin-guard SEC-01).

Запуск: python -m pytest tests/test_skills_marketplace.py -q
"""
import json
import os
import sys
import types
import zipfile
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
from core.skills.marketplace import (MKT_OWNER, MKT_SCHEMA_VERSION, Marketplace,  # noqa: E402
                                     set_marketplace)

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

GOOD_MD = "---\nname: {name}\nversion: 1.0.0\ndescription: d\nauthor: tester\ncapabilities: [demo.read]\n---\n\n# {name}\n"
GOOD_SCHEMA = '{"type":"object","properties":{}}'


def _pkg(tmp_path, name, md=None, schema=GOOD_SCHEMA, extra=None):
    p = tmp_path / 'pkg' / name
    p.mkdir(parents=True, exist_ok=True)
    (p / 'skill.md').write_text(md or GOOD_MD.format(name=name), encoding='utf-8')
    (p / 'tool.schema.json').write_text(schema, encoding='utf-8')
    for fn, content in (extra or {}).items():
        (p / fn).write_text(content, encoding='utf-8')
    return str(p)


def _zip_of(tmp_path, src_dir, zip_path, entries=None):
    with zipfile.ZipFile(str(zip_path), 'w', zipfile.ZIP_DEFLATED) as z:
        if entries is not None:
            for name, data in entries.items():
                z.writestr(name, data)
        else:
            for fn in ('skill.md', 'tool.schema.json', 'manifest.json'):
                fp = os.path.join(src_dir, fn)
                if os.path.isfile(fp):
                    z.write(fp, fn)
    return str(zip_path)


def _stub_sandbox(monkeypatch, result):
    mod = types.ModuleType('core.sandbox')
    mod.verify_package = lambda p: dict(result)
    monkeypatch.setitem(sys.modules, 'core.sandbox', mod)
    return mod


@pytest.fixture()
def env(tmp_path):
    mgr = SkillManager(str(tmp_path), skills_dir=str(tmp_path / 'skills'))
    mp = Marketplace(str(tmp_path))
    old_sm = skills_manager_mod._manager
    old_mp = mkt_mod._marketplace
    skills_manager_mod.set_skill_manager(mgr)
    set_marketplace(mp)
    yield SimpleNamespace(tmp=tmp_path, mgr=mgr, mp=mp)
    skills_manager_mod.set_skill_manager(old_sm)
    set_marketplace(old_mp)


# --------------------------------------------------------------- sign / verify (MKT-01)

def test_sign_and_verify_dir_roundtrip(env):
    src = _pkg(env.tmp, 'alpha')
    r = env.mp.sign_package(src, 'local-dev')
    assert r['success'] is True and r['package_id'] == 'alpha@1.0.0'
    assert r['key_created'] is True and len(r['hash']) == 64
    assert os.path.isfile(os.path.join(src, 'manifest.json'))
    v = env.mp.verify_package_manifest(src)
    assert v['ok'] is True and v['reason'] == 'ok'
    assert v['signer'] == 'local-dev' and v['hash'] == r['hash']
    assert v['package'] == {'name': 'alpha', 'version': '1.0.0'}
    assert set(v['files']) == {'skill.md', 'tool.schema.json'}
    # re-sign не создаёт новый ключ
    r2 = env.mp.sign_package(src, 'local-dev')
    assert r2['success'] is True and r2['key_created'] is False


def test_sign_and_verify_zip_roundtrip(env):
    src = _pkg(env.tmp, 'zipped')
    env.mp.sign_package(src, 'local-dev')
    zp = _zip_of(env.tmp, src, env.tmp / 'zipped.zip')
    s = env.mp.sign_package(zp, 'local-dev')
    assert s['success'] is True and s['signed_path'].endswith('.signed.zip')
    v = env.mp.verify_package_manifest(s['signed_path'])
    assert v['ok'] is True and v['package']['name'] == 'zipped' and v['signer'] == 'local-dev'


def test_verify_fail_closed_unsigned_package(env):
    src = _pkg(env.tmp, 'unsigned')
    v = env.mp.verify_package_manifest(src)
    assert v['ok'] is False and v['reason'] == 'missing_manifest'
    assert v['signer'] is None and v['hash'] is None


def test_verify_tampered_file_is_hash_mismatch(env):
    src = _pkg(env.tmp, 'tamper')
    env.mp.sign_package(src, 'local-dev')
    with open(os.path.join(src, 'skill.md'), 'a', encoding='utf-8') as f:
        f.write('tampered\n')
    v = env.mp.verify_package_manifest(src)
    assert v['ok'] is False and v['reason'] == 'hash_mismatch'


def test_verify_tampered_signature_is_signature_invalid(env):
    src = _pkg(env.tmp, 'badsig')
    env.mp.sign_package(src, 'local-dev')
    mp = os.path.join(src, 'manifest.json')
    m = json.loads(open(mp, encoding='utf-8').read())
    m['signature']['value'] = '0' * 64
    with open(mp, 'w', encoding='utf-8') as f:
        json.dump(m, f)
    v = env.mp.verify_package_manifest(src)
    assert v['ok'] is False and v['reason'] == 'signature_invalid'


def test_verify_unknown_key_fails_closed(env):
    src = _pkg(env.tmp, 'nokey')
    env.mp.sign_package(src, 'local-dev')
    os.unlink(os.path.join(env.mp.dir, 'keys', 'local-dev.key'))
    v = env.mp.verify_package_manifest(src)
    assert v['ok'] is False and v['reason'] == 'unknown_key'


def test_verify_unknown_schema_fails_closed(env):
    src = _pkg(env.tmp, 'badschema')
    env.mp.sign_package(src, 'local-dev')
    mp = os.path.join(src, 'manifest.json')
    m = json.loads(open(mp, encoding='utf-8').read())
    m['schema_version'] = 99
    with open(mp, 'w', encoding='utf-8') as f:
        json.dump(m, f)
    v = env.mp.verify_package_manifest(src)
    assert v['ok'] is False and v['reason'] == 'unknown_schema'


def test_verify_rejects_injection_extra_file_and_zip_traversal(env):
    src = _pkg(env.tmp, 'evil', extra={'evil.py': 'print(1)'})
    env.mp.sign_package(src, 'local-dev')  # sign тоже читает пакет — но extra-файл режет чтение
    # sign упал на чтении? нет: sign читает пакет целиком — extra → injection_rejected
    v = env.mp.verify_package_manifest(src)
    assert v['ok'] is False and v['reason'] == 'injection_rejected'
    bad_zip = _zip_of(env.tmp, None, env.tmp / 'bad.zip',
                      entries={'../evil.txt': 'x', 'skill.md': GOOD_MD.format(name='x'),
                               'tool.schema.json': GOOD_SCHEMA})
    v2 = env.mp.verify_package_manifest(bad_zip)
    assert v2['ok'] is False and v2['reason'] == 'injection_rejected'


def test_sign_rejects_injection_package(env):
    src = _pkg(env.tmp, 'evil2', extra={'notes.txt': 'x'})
    r = env.mp.sign_package(src, 'local-dev')
    assert r['success'] is False and r['code'] == 'injection_rejected'


def test_verify_rejects_symlinked_package_file(env):
    src = _pkg(env.tmp, 'linkpkg')
    link = os.path.join(src, 'linked.md')
    try:
        os.symlink(os.path.join(src, 'skill.md'), link)
    except OSError:
        pytest.skip('symlink not permitted on this platform')
    v = env.mp.verify_package_manifest(src)
    assert v['ok'] is False and v['reason'] == 'injection_rejected'


# --------------------------------------------------------------- install: fail closed + sandbox contract

def test_install_fail_closed_when_sandbox_module_unavailable(env, monkeypatch):
    monkeypatch.setitem(sys.modules, 'core.sandbox', None)
    src = _pkg(env.tmp, 'alpha')
    env.mp.sign_package(src, 'local-dev')
    r = env.mp.install_package(src)
    assert r['success'] is False and r['code'] == 'sandbox_unavailable'
    assert env.mgr.get('alpha') is None


def test_install_fail_closed_unsigned(env, monkeypatch):
    _stub_sandbox(monkeypatch, {'ok': True, 'reason': 'ok', 'signer': 'sb', 'hash': None})
    src = _pkg(env.tmp, 'unsigned')
    r = env.mp.install_package(src)
    assert r['success'] is False and r['code'] == 'missing_manifest'
    assert env.mgr.get('unsigned') is None


def test_install_fail_closed_when_sandbox_rejects(env, monkeypatch):
    _stub_sandbox(monkeypatch, {'ok': False, 'reason': 'malicious', 'signer': 'sb', 'hash': None})
    src = _pkg(env.tmp, 'alpha')
    s = env.mp.sign_package(src, 'local-dev')
    r = env.mp.install_package(src)
    assert r['success'] is False and r['code'] == 'malicious'
    assert env.mgr.get('alpha') is None


def test_install_fail_closed_on_sandbox_hash_mismatch(env, monkeypatch):
    _stub_sandbox(monkeypatch, {'ok': True, 'reason': 'ok', 'signer': 'sb', 'hash': '0' * 64})
    src = _pkg(env.tmp, 'alpha')
    env.mp.sign_package(src, 'local-dev')
    r = env.mp.install_package(src)
    assert r['success'] is False and r['code'] == 'hash_mismatch'
    assert env.mgr.get('alpha') is None


def test_install_happy_path_records_index_provenance_audit(env, monkeypatch):
    src = _pkg(env.tmp, 'alpha')
    s = env.mp.sign_package(src, 'local-dev')
    _stub_sandbox(monkeypatch, {'ok': True, 'reason': 'ok', 'signer': 'sb', 'hash': s['hash']})
    r = env.mp.install_package(src)
    assert r['success'] is True and r['package_id'] == 'alpha@1.0.0'
    assert r['signer'] == 'local-dev' and r['hash'] == s['hash']
    rec = env.mgr.get('alpha')
    assert rec is not None and rec.valid
    # skills index.json: source = исходный путь пакета (source_label), sha256 файлов
    raw = json.loads(open(env.mgr.index_path, encoding='utf-8').read())
    entry = raw['data']['packages']['alpha']
    assert entry['source'] == src and all(len(v) == 64 for v in entry['files'].values())
    # marketplace index.json: envelope + provenance who/from/how
    mraw = json.loads(open(env.mp.index_path, encoding='utf-8').read())
    assert mraw['owner'] == MKT_OWNER and mraw['schema_version'] == MKT_SCHEMA_VERSION
    me = mraw['data']['packages']['alpha@1.0.0']
    assert me['signer'] == 'local-dev' and me['hash'] == s['hash'] and me['source'] == src
    prov = me['provenance']
    assert prov['who'] == {'signer': 'local-dev', 'key_id': 'local-dev', 'author': 'tester'}
    assert prov['from'] == src and prov['how']['alg'] == 'HMAC-SHA256' and prov['how']['hash'] == s['hash']
    assert prov['how']['sandbox'] == 'ok'
    # audit + chain (MKT-02)
    events = [e['event'] for e in env.mp.chain('alpha@1.0.0')]
    assert 'sign' in events and 'install' in events
    tail = env.mp.audit_tail(50)
    assert any(e['event'] == 'install' and e['package_id'] == 'alpha@1.0.0' for e in tail)


def test_install_from_zip(env, monkeypatch):
    src = _pkg(env.tmp, 'zipped')
    env.mp.sign_package(src, 'local-dev')
    zp = _zip_of(env.tmp, src, env.tmp / 'zipped.zip')
    s = env.mp.sign_package(zp, 'local-dev')
    _stub_sandbox(monkeypatch, {'ok': True, 'reason': 'ok', 'signer': 'sb', 'hash': s['hash']})
    r = env.mp.install_package(s['signed_path'])
    assert r['success'] is True and env.mgr.get('zipped') is not None
    assert r['entry']['source'].endswith('.signed.zip')


# --------------------------------------------------------------- revocation (R-063)

def test_revoke_blocks_reinstall_and_removes_from_index_and_skills(env, monkeypatch):
    src = _pkg(env.tmp, 'alpha')
    s = env.mp.sign_package(src, 'local-dev')
    _stub_sandbox(monkeypatch, {'ok': True, 'reason': 'ok', 'signer': 'sb', 'hash': s['hash']})
    assert env.mp.install_package(src)['success'] is True
    rv = env.mp.revoke('alpha@1.0.0', reason='compromised')
    assert rv['success'] is True and rv['revoked'] == ['alpha@1.0.0']
    assert rv['removed_skills'] == ['alpha']
    assert env.mgr.get('alpha') is None  # навык удалён из data/skills
    li = env.mp.list()
    assert li['success'] is True
    assert 'alpha@1.0.0' not in li['marketplace']['packages']  # удалён из индекса
    assert li['marketplace']['revoked']['alpha@1.0.0']['reason'] == 'compromised'
    r2 = env.mp.install_package(src)
    assert r2['success'] is False and r2['code'] == 'revoked'
    events = [e['event'] for e in env.mp.chain('alpha@1.0.0')]
    assert 'revoke' in events and 'install_rejected' in events


def test_revoke_by_plain_name_and_not_found(env):
    src = _pkg(env.tmp, 'beta')
    s = env.mp.sign_package(src, 'local-dev')
    rv = env.mp.revoke('beta')
    # beta не в индексе (install не вызывали) — но revoke по имени из revoked/index → not_found
    assert rv['success'] is False and rv['code'] == 'not_found'
    # теперь установим (со стабом) и revoke по имени
    import types as _t
    mod = _t.ModuleType('core.sandbox')
    mod.verify_package = lambda p: {'ok': True, 'reason': 'ok', 'hash': s['hash']}
    # НЕ del sys.modules: повторный import пере-exec'ит пакет в новый объект модуля,
    # и чужие monkeypatch.setattr(sb, 'POLICY_PATH', ...) перестают доставать load_policy.
    old_sb = sys.modules.get('core.sandbox')
    sys.modules['core.sandbox'] = mod
    try:
        assert env.mp.install_package(src)['success'] is True
        rv2 = env.mp.revoke('beta', reason='by-name')
        assert rv2['success'] is True and rv2['revoked'] == ['beta@1.0.0']
        assert env.mgr.get('beta') is None
    finally:
        if old_sb is not None:
            sys.modules['core.sandbox'] = old_sb
        else:
            del sys.modules['core.sandbox']


# --------------------------------------------------------------- e2e REST /api/skills/marketplace/*

class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def _build_app():
    app = FastAPI(title='drmAIcu skills marketplace e2e')
    app.middleware('http')(local_origin_guard)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture()
def client(env, monkeypatch):
    _stub_sandbox(monkeypatch, {'ok': True, 'reason': 'ok', 'signer': 'sb', 'hash': None})
    return TestClient(_build_app(), base_url='http://localhost:8080')


def test_api_marketplace_routes_not_shadowed_by_name_route(client):
    r = client.get('/api/skills/marketplace')
    assert r.status_code == 200 and r.json()['success'] is True
    assert 'marketplace' in r.json() and 'packages' in r.json()['marketplace']
    r = client.get('/api/skills/marketplace/revoked')
    assert r.status_code == 200 and 'revoked' in r.json()
    r = client.get('/api/skills/marketplace/audit')
    assert r.status_code == 200 and isinstance(r.json()['audit'], list)


def test_api_mutating_marketplace_requires_origin(client, env):
    src = _pkg(env.tmp, 'alpha')
    r = client.post('/api/skills/marketplace/sign', json={'path': src, 'key_id': 'local-dev'})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    r = client.post('/api/skills/marketplace/install', json={'path': src})
    assert r.status_code == 403
    r = client.post('/api/skills/marketplace/revoke', json={'package_id': 'alpha@1.0.0'})
    assert r.status_code == 403


def test_api_sign_verify_install_revoke_flow(client, env):
    src = _pkg(env.tmp, 'gamma')
    r = client.post('/api/skills/marketplace/sign', json={'path': src, 'key_id': 'local-dev'},
                    headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    pid = r.json()['package_id']
    assert pid == 'gamma@1.0.0'
    r = client.post('/api/skills/marketplace/verify', json={'path': src}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['ok'] is True and r.json()['signer'] == 'local-dev'
    # unsigned → 422, fail closed
    src2 = _pkg(env.tmp, 'unsigned')
    r = client.post('/api/skills/marketplace/verify', json={'path': src2}, headers=GOOD_ORIGIN)
    assert r.status_code == 422 and r.json()['success'] is False and r.json()['reason'] == 'missing_manifest'
    r = client.post('/api/skills/marketplace/install', json={'path': src}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True and r.json()['package_id'] == pid
    r = client.get('/api/skills/marketplace')
    assert pid in r.json()['marketplace']['packages']
    r = client.get('/api/skills/marketplace/chain/' + pid)
    assert r.status_code == 200
    events = [e['event'] for e in r.json()['chain']]
    assert 'sign' in events and 'install' in events
    r = client.post('/api/skills/marketplace/revoke', json={'package_id': pid, 'reason': 'test'},
                    headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    assert r.json()['removed_skills'] == ['gamma']
    r = client.get('/api/skills/marketplace')
    assert pid not in r.json()['marketplace']['packages']
    assert pid in r.json()['marketplace']['revoked']
    r = client.post('/api/skills/marketplace/install', json={'path': src}, headers=GOOD_ORIGIN)
    assert r.status_code == 422 and r.json()['code'] == 'revoked'
    r = client.post('/api/skills/marketplace/revoke', json={'package_id': 'nope@9.9.9'}, headers=GOOD_ORIGIN)
    assert r.status_code == 404 and r.json()['code'] == 'not_found'
    # установленный навык реально удалён из data/skills
    assert env.mgr.get('gamma') is None


def test_install_fail_closed_on_unknown_schema_index(env, monkeypatch):
    src = _pkg(env.tmp, 'alpha')
    s = env.mp.sign_package(src, 'local-dev')
    _stub_sandbox(monkeypatch, {'ok': True, 'reason': 'ok', 'signer': 'sb', 'hash': s['hash']})
    import json as _json
    with open(env.mp.index_path, 'w', encoding='utf-8') as f:
        _json.dump({'owner': MKT_OWNER, 'schema_version': 99, 'data': {'packages': {}}}, f)
    r = env.mp.install_package(src)
    assert r['success'] is False and r['code'] == 'index_unavailable'
    assert env.mgr.get('alpha') is None  # fail closed: до распаковки
    li = env.mp.list()
    assert li['success'] is False and li['code'] == 'index_unavailable'
    rv = env.mp.revoke('alpha@1.0.0')
    assert rv['success'] is False and rv['code'] == 'index_unavailable'
