# -*- coding: utf-8 -*-
"""SKILL-03 file skills (R-075, lane12 SKILL2, issue #127): файловые операции в границах FILE-01 —
чтение/поиск/обзор; WRITE — только через single-use confirmation token; удаление/системные области =
CRITICAL; пути только через safe_path-confinement (никакого symlink-escape, fail closed); секреты не читаются.
Интеграция с marketplace: rev/validate обязателен (unsigned import file-скилла → marketplace_required).
REST: /api/skills/contract, /api/skills/files/* (origin-guard на mutating).

Запуск: python -m pytest tests/test_skills_fileskill.py -q
"""
import json
import os
import sys
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core.plugins.confirmations import ConfirmationManager  # noqa: E402
from core.skills import manager as skills_manager_mod  # noqa: E402
from core.skills import marketplace as mkt_mod  # noqa: E402
from core.skills.fileskill import FileSkillOps, safe_rel  # noqa: E402
from core.skills.manager import SkillManager  # noqa: E402
from core.skills.marketplace import Marketplace, set_marketplace  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

FILE_MD = (
    "---\nname: file-ops\nversion: 2.0.0\ncontract: \"2.0\"\ndescription: d\naccess: READ\n"
    "capabilities:\n"
    "  - target: files.read\n"
    "  - target: files.list\n"
    "  - target: files.search\n"
    "  - target: files.write\n    access: WRITE\n"
    "  - target: files.delete\n    access: CRITICAL\n"
    "---\n\n# file-ops\n"
)
FILE_SCHEMA = json.dumps({'type': 'object', 'properties': {'path': {'type': 'string'},
                                                            'content': {'type': 'string'},
                                                            'pattern': {'type': 'string'}}})


@pytest.fixture()
def env(tmp_path):
    (tmp_path / 'notes').mkdir()
    (tmp_path / 'notes' / 'a.txt').write_text('hello world\nsecond line\n', encoding='utf-8')
    (tmp_path / 'main.py').write_text('# main\n', encoding='utf-8')
    sec = tmp_path / 'data' / 'plugins' / 'secrets'
    sec.mkdir(parents=True)
    (sec / 'k.key').write_text('TOP-SECRET-VALUE\n', encoding='utf-8')
    os.symlink(str(tmp_path / 'notes' / 'a.txt'), str(tmp_path / 'notes' / 'in-link.txt'))
    os.symlink('/etc/hostname', str(tmp_path / 'notes' / 'out-link.txt'))
    os.symlink('/etc', str(tmp_path / 'notes' / 'etc-link'))
    cm = ConfirmationManager(None)
    ops = FileSkillOps(str(tmp_path), confirmations=cm)
    yield types.SimpleNamespace(tmp=tmp_path, ops=ops, cm=cm)


# --------------------------------------------------------------- safe_rel / confinement

def test_safe_rel_confinement_fail_closed(env):
    tmp = str(env.tmp)
    assert safe_rel(tmp, 'notes/a.txt') == os.path.join(tmp, 'notes', 'a.txt')
    assert safe_rel(tmp, '../outside.txt') is None
    assert safe_rel(tmp, '/etc/passwd') is None
    assert safe_rel(tmp, 'C:/x') is None
    assert safe_rel(tmp, 'a\\b') is None
    assert safe_rel(tmp, 'a\x00b') is None
    assert safe_rel(tmp, None) is None
    assert safe_rel(tmp, 'notes/etc-link/hostname') is None  # symlink-dir escape


# --------------------------------------------------------------- READ ops

def test_read_ok_and_flags(env):
    r = env.ops.exec_capability('files.read', {'path': 'notes/a.txt'})
    assert r['success'] and r['access'] == 'READ'
    assert r['result']['content'].startswith('hello world') and len(r['result']['sha256']) == 64
    assert r['result']['critical'] is False and r['result']['truncated'] is False


def test_read_refuses_escape_links_and_missing(env):
    assert env.ops.exec_capability('files.read', {'path': '../x.txt'})['code'] == 'path_forbidden'
    assert env.ops.exec_capability('files.read', {'path': '/etc/passwd'})['code'] == 'path_forbidden'
    assert env.ops.exec_capability('files.read', {'path': 'notes/etc-link/hostname'})['code'] == 'path_forbidden'
    assert env.ops.exec_capability('files.read', {'path': 'notes/in-link.txt'})['code'] == 'link_forbidden'
    assert env.ops.exec_capability('files.read', {'path': 'notes/out-link.txt'})['code'] == 'link_forbidden'
    assert env.ops.exec_capability('files.read', {'path': 'notes/missing.txt'})['code'] == 'not_found'
    r = env.ops.exec_capability('files.read', {'path': 'main.py'})
    assert r['success'] and r['result']['critical'] is True


def test_read_with_token_rejected(env):
    r = env.ops.exec_capability('files.read', {'path': 'notes/a.txt'}, confirmation_token='x')
    assert r['success'] is False and r['code'] == 'unexpected_confirmation'


def test_list_marks_links_and_skips_secrets(env):
    r = env.ops.exec_capability('files.list', {'path': 'notes'})
    assert r['success']
    by = {e['path']: e for e in r['result']['entries']}
    assert by['notes/a.txt']['type'] == 'file'
    assert by['notes/in-link.txt']['type'] == 'link'
    assert by['notes/etc-link']['type'] == 'link'  # не следует в link-директорию
    r = env.ops.exec_capability('files.list', {'path': '.'})
    assert not any(e['path'].startswith('data/plugins/secrets') for e in r['result']['entries'])


def test_search_finds_skips_links_and_secrets_caps(env):
    r = env.ops.exec_capability('files.search', {'pattern': 'second'})
    assert r['success'] and [m['path'] for m in r['result']['matches']] == ['notes/a.txt']
    assert r['result']['skipped_links'] >= 2
    r = env.ops.exec_capability('files.search', {'pattern': 'TOP-SECRET'})
    assert r['success'] and r['result']['matches'] == []
    r = env.ops.exec_capability('files.search', {'pattern': '['})
    assert r['success'] is False and r['code'] == 'invalid_pattern'
    r = env.ops.exec_capability('files.search', {'pattern': 'line', 'max_results': 1})
    assert r['result']['truncated'] is True and len(r['result']['matches']) == 1


# --------------------------------------------------------------- WRITE / CRITICAL (single-use token)

def test_write_requires_confirmation_then_atomic_write(env):
    r = env.ops.exec_capability('files.write', {'path': 'notes/b.txt', 'content': 'x'})
    assert r['success'] is False and r['code'] == 'confirmation_required' and r['access'] == 'WRITE'
    tok = r['confirmation']['id']
    assert env.cm.peek(tok) is not None
    r = env.ops.exec_capability('files.write', {'path': 'notes/b.txt', 'content': 'x'},
                                confirmation_token=tok)
    assert r['success'] and (env.tmp / 'notes' / 'b.txt').read_text(encoding='utf-8') == 'x'
    assert not os.path.exists(str(env.tmp / 'notes' / 'b.txt.tmp'))
    r = env.ops.exec_capability('files.write', {'path': 'notes/b.txt', 'content': 'x'},
                                confirmation_token=tok)
    assert r['code'] == 'confirmation_invalid'  # replay


def test_write_critical_path_lifts_to_critical_policy(env):
    r = env.ops.exec_capability('files.write', {'path': 'main.py', 'content': 'x'})
    assert r['code'] == 'confirmation_required' and r['access'] == 'CRITICAL'
    assert r['confirmation']['policy'] == 'critical'
    tok = r['confirmation']['id']
    r = env.ops.exec_capability('files.write', {'path': 'main.py', 'content': 'x'},
                                confirmation_token=tok)
    assert r['success'] and (env.tmp / 'main.py').read_text(encoding='utf-8') == 'x'


def test_write_link_forbidden_even_with_token(env):
    r = env.ops.exec_capability('files.write', {'path': 'notes/in-link.txt', 'content': 'x'})
    tok = r['confirmation']['id']
    r = env.ops.exec_capability('files.write', {'path': 'notes/in-link.txt', 'content': 'x'},
                                confirmation_token=tok)
    assert r['code'] == 'link_forbidden'
    assert (env.tmp / 'notes' / 'a.txt').read_text(encoding='utf-8').startswith('hello')  # цель не тронута


def test_write_expected_sha_integrity(env):
    sha = env.ops.exec_capability('files.read', {'path': 'notes/a.txt'})['result']['sha256']
    r = env.ops.exec_capability('files.write', {'path': 'notes/a.txt', 'content': 'new',
                                                 'expected_sha': '0' * 64})
    tok = r['confirmation']['id']
    r = env.ops.exec_capability('files.write', {'path': 'notes/a.txt', 'content': 'new',
                                                 'expected_sha': '0' * 64}, confirmation_token=tok)
    assert r['code'] == 'sha_mismatch'
    r = env.ops.exec_capability('files.write', {'path': 'notes/a.txt', 'content': 'new',
                                                 'expected_sha': sha})
    tok = r['confirmation']['id']
    r = env.ops.exec_capability('files.write', {'path': 'notes/a.txt', 'content': 'new',
                                                 'expected_sha': sha}, confirmation_token=tok)
    assert r['success'] and (env.tmp / 'notes' / 'a.txt').read_text(encoding='utf-8') == 'new'


def test_delete_is_critical_and_file01_rules(env):
    (env.tmp / 'notes' / 'del.txt').write_text('bye\n', encoding='utf-8')
    r = env.ops.exec_capability('files.delete', {'path': 'notes/del.txt'})
    assert r['code'] == 'confirmation_required' and r['access'] == 'CRITICAL'
    assert r['confirmation']['policy'] == 'critical'
    tok = r['confirmation']['id']
    r = env.ops.exec_capability('files.delete', {'path': 'notes/del.txt'}, confirmation_token=tok)
    assert r['success'] and not (env.tmp / 'notes' / 'del.txt').exists()
    # link никогда не удаляется через API (FILE-01 keep)
    r = env.ops.exec_capability('files.delete', {'path': 'notes/in-link.txt'})
    tok = r['confirmation']['id']
    r = env.ops.exec_capability('files.delete', {'path': 'notes/in-link.txt'}, confirmation_token=tok)
    assert r['code'] == 'link_forbidden' and os.path.lexists(str(env.tmp / 'notes' / 'in-link.txt'))
    # critical/system — только ручное удаление
    r = env.ops.exec_capability('files.delete', {'path': 'main.py'})
    tok = r['confirmation']['id']
    r = env.ops.exec_capability('files.delete', {'path': 'main.py'}, confirmation_token=tok)
    assert r['code'] == 'critical_forbidden' and (env.tmp / 'main.py').exists()


def test_write_without_gateway_fails_closed(tmp_path):
    ops = FileSkillOps(str(tmp_path), confirmations=None)
    r = ops.exec_capability('files.write', {'path': 'x.txt', 'content': 'x'})
    assert r['success'] is False and r['code'] == 'gateway_unavailable'
    r = ops.exec_capability('files.read', {'path': 'x.txt'})
    assert r['code'] == 'not_found'  # READ работает и без gateway


def test_unknown_file_capability(env):
    r = env.ops.exec_capability('files.nope', {})
    assert r['success'] is False and r['code'] == 'unknown_capability'
    r = env.ops.exec_capability('files.delete', {}, declared_access='READ')
    assert r['code'] == 'access_mismatch'


# --------------------------------------------------------------- marketplace: rev/validate обязателен

def test_file_skill_installs_only_via_signed_marketplace(tmp_path, monkeypatch):
    mod = types.ModuleType('core.sandbox')
    mod.verify_package = lambda p: {'ok': True, 'reason': 'ok', 'signer': 'local-dev', 'hash': None}
    monkeypatch.setitem(sys.modules, 'core.sandbox', mod)

    mgr = SkillManager(str(tmp_path), skills_dir=str(tmp_path / 'skills'))
    mp = Marketplace(str(tmp_path))
    old_sm, old_mp = skills_manager_mod._manager, mkt_mod._marketplace
    skills_manager_mod.set_skill_manager(mgr)
    set_marketplace(mp)
    try:
        pkg = tmp_path / 'pkg' / 'file-ops'
        pkg.mkdir(parents=True)
        (pkg / 'skill.md').write_text(FILE_MD, encoding='utf-8')
        (pkg / 'tool.schema.json').write_text(FILE_SCHEMA, encoding='utf-8')
        # unsigned local import → marketplace_required (fail closed)
        r = mgr.import_package(str(pkg))
        assert r['success'] is False and r['code'] == 'marketplace_required'
        # signed marketplace flow: sign → verify → install (rev/validate) → skill валиден и exec'ится
        s = mp.sign_package(str(pkg), 'local-dev')
        assert s['success']
        v = mp.verify_package_manifest(str(pkg))
        assert v['ok']
        # sandbox hash должен совпасть с manifest hash
        monkeypatch.setitem(sys.modules, 'core.sandbox', types.SimpleNamespace(
            verify_package=lambda p: {'ok': True, 'reason': 'ok', 'signer': 'local-dev', 'hash': s['hash']}))
        r = mp.install_package(str(pkg), mgr=mgr)
        assert r['success'] and r['name'] == 'file-ops'
        rec = mgr.get('file-ops')
        assert rec is not None and rec.valid and rec.contract_version == '2.0'
        # revocation: повторная установка отклоняется (fail closed)
        mp.revoke('file-ops@2.0.0', 'test')
        r = mp.install_package(str(pkg), mgr=mgr)
        assert r['success'] is False and r['code'] == 'revoked'
    finally:
        skills_manager_mod.set_skill_manager(old_sm)
        set_marketplace(old_mp)


# --------------------------------------------------------------- REST e2e

class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    (tmp_path / 'notes').mkdir()
    (tmp_path / 'notes' / 'a.txt').write_text('hello\n', encoding='utf-8')
    mgr = SkillManager(str(tmp_path), skills_dir=str(tmp_path / 'skills'))
    old_sm = skills_manager_mod._manager
    skills_manager_mod.set_skill_manager(mgr)

    from core.plugins import routes as plugin_routes
    from core.plugins.manager import PluginManager
    old_pm = plugin_routes._manager
    pm = PluginManager(base_dir=str(tmp_path), builtin_dir=str(tmp_path / 'pb'))
    plugin_routes.set_manager(pm)

    app = FastAPI(title='skills files e2e')
    app.middleware('http')(local_origin_guard)
    for router in ALL_ROUTERS:
        app.include_router(router)
    yield TestClient(_LoopbackClient(app), base_url='http://localhost:8080'), mgr, tmp_path
    skills_manager_mod.set_skill_manager(old_sm)
    plugin_routes.set_manager(old_pm)


def test_contract_endpoint_read_only(client):
    c, _mgr, _tmp = client
    r = c.get('/api/skills/contract')
    assert r.status_code == 200
    ct = r.json()['contract']
    assert ct['contract_version'] == '2.0' and ct['backward_compatible'] is True
    assert ct['access_classes'] == ['READ', 'WRITE', 'CRITICAL']
    assert ct['file_capabilities']['files.delete'] == 'CRITICAL'


def test_files_endpoints_origin_guard_and_flow(client):
    c, mgr, tmp = client
    # mutating без Origin → 403 origin_required
    r = c.post('/api/skills/files/read', json={'path': 'notes/a.txt'})
    assert r.status_code == 403
    # read (same-origin) → ok
    r = c.post('/api/skills/files/read', json={'path': 'notes/a.txt'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['result']['content'].replace('\r\n', '\n') == 'hello\n'
    # search / list
    r = c.post('/api/skills/files/search', json={'pattern': 'hello'}, headers=GOOD_ORIGIN)
    assert r.json()['result']['matches'][0]['path'] == 'notes/a.txt'
    r = c.post('/api/skills/files/list', json={'path': 'notes'}, headers=GOOD_ORIGIN)
    assert any(e['path'] == 'notes/a.txt' for e in r.json()['result']['entries'])
    # escape → 400 path_forbidden
    r = c.post('/api/skills/files/read', json={'path': '../x'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'path_forbidden'
    # write без token → confirmation_required; с token → 200
    r = c.post('/api/skills/files/write', json={'path': 'notes/b.txt', 'content': 'x'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'confirmation_required'
    tok = r.json()['confirmation']['id']
    r = c.post('/api/skills/files/write', json={'path': 'notes/b.txt', 'content': 'x',
                                                'confirmation_token': tok}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and (tmp / 'notes' / 'b.txt').read_text(encoding='utf-8') == 'x'
    # delete: CRITICAL token
    r = c.post('/api/skills/files/delete', json={'path': 'notes/b.txt'}, headers=GOOD_ORIGIN)
    assert r.json()['code'] == 'confirmation_required' and r.json()['access'] == 'CRITICAL'
    tok = r.json()['confirmation']['id']
    r = c.post('/api/skills/files/delete', json={'path': 'notes/b.txt', 'confirmation_token': tok},
               headers=GOOD_ORIGIN)
    assert r.status_code == 200 and not (tmp / 'notes' / 'b.txt').exists()
