# -*- coding: utf-8 -*-
"""R-076 (lane14 SKILL-IMPORT, issue #134): import-before-trust — core/skills/import_guard.py +
SkillManager.preview_import/import_package(review_token)/validate_installed + REST /api/skills/import/preview,
/api/skills/import, /api/skills/{name}/verify.

Покрытие: scan (dir/zip, injection: чужие файлы, symlink/reparse, zip-traversal/symlink-entries/oversize),
manifest (подпись+hash проверяются всегда, tamper → fail closed), sandbox-контракт (lazy, недоступен → fail closed),
review_token (single-use, привязка к source+content hash), rev/validate (rev/revs в index.json, повторный hash
после записи, validate_installed + tamper), default access READ для импортированных пакетов, R-067 fix в
core/skills (capabilities отдают нормализованный `level`), e2e REST (origin-guard 403 без Origin).

Запуск: python -m pytest tests/test_skills_import_guard.py -q
"""
import json
import os
import sys
import types
import zipfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core.skills import import_guard  # noqa: E402
from core.skills import manager as skills_manager_mod  # noqa: E402
from core.skills.manager import SkillManager  # noqa: E402
from core.skills.marketplace import Marketplace  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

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


def _zip(tmp_path, name, entries, symlink_entry=None):
    p = tmp_path / 'pkg' / (name + '.zip')
    p.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(p, 'w') as z:
        for fn, content in entries.items():
            z.writestr(fn, content)
        if symlink_entry:
            info = zipfile.ZipInfo(symlink_entry, date_time=(1980, 1, 1, 0, 0, 0))
            info.external_attr = (0o120777 << 16)
            z.writestr(info, '/etc/passwd')
    return str(p)


def _stub_sandbox(monkeypatch, result):
    mod = types.ModuleType('core.sandbox')
    mod.verify_package = lambda p: dict(result)
    monkeypatch.setitem(sys.modules, 'core.sandbox', mod)


@pytest.fixture()
def mgr(tmp_path):
    return SkillManager(str(tmp_path), skills_dir=str(tmp_path / 'skills'))


# ------------------------------------------------------------- scan_package

def test_scan_dir_ok_and_hashes(tmp_path):
    src = _pkg(tmp_path, 'alpha')
    files, code, report = import_guard.scan_package(src, allow_manifest=True)
    assert code is None and set(files) == {'skill.md', 'tool.schema.json'}
    hashes = import_guard.hash_files(files)
    assert all(len(v) == 64 for v in hashes.values())
    assert len(import_guard.content_hash_of(hashes)) == 64


def test_scan_rejects_extra_files_and_remote(tmp_path):
    src = _pkg(tmp_path, 'evil', extra={'evil.py': 'print(1)'})
    files, code, _ = import_guard.scan_package(src, allow_manifest=True)
    assert files is None and code == 'injection_rejected'
    files, code, _ = import_guard.scan_package('https://example.com/pkg.zip')
    assert files is None and code in ('invalid_source', 'invalid_package')
    files, code, _ = import_guard.scan_package('/nonexistent/dir')
    assert files is None and code == 'invalid_source'


def test_scan_rejects_symlink_file_and_dir(tmp_path):
    src = _pkg(tmp_path, 'linkpkg')
    try:
        os.symlink(os.path.join(src, 'skill.md'), os.path.join(src, 'linked.md'))
        os.symlink(tmp_path, os.path.join(src, 'subdir'))
    except OSError:
        pytest.skip('symlinks not permitted on this platform')
    files, code, _ = import_guard.scan_package(src, allow_manifest=True)
    assert files is None and code == 'injection_rejected'


def test_scan_zip_ok_traversal_symlink_dup_oversize(tmp_path):
    good = _zip(tmp_path, 'zgood', {'skill.md': GOOD_MD.format(name='zgood'),
                                    'tool.schema.json': GOOD_SCHEMA})
    files, code, _ = import_guard.scan_package(good, allow_manifest=True)
    assert code is None and set(files) == {'skill.md', 'tool.schema.json'}
    trav = _zip(tmp_path, 'ztrav', {'../evil.py': 'x', 'skill.md': GOOD_MD.format(name='ztrav'),
                                    'tool.schema.json': GOOD_SCHEMA})
    assert import_guard.scan_package(trav)[1] == 'injection_rejected'
    sym = _zip(tmp_path, 'zsym', {'skill.md': GOOD_MD.format(name='zsym'), 'tool.schema.json': GOOD_SCHEMA},
               symlink_entry='skill.md') if False else _zip(
        tmp_path, 'zsym2', {'skill.md': GOOD_MD.format(name='zsym2'), 'tool.schema.json': GOOD_SCHEMA},
        symlink_entry='link.md')
    assert import_guard.scan_package(sym)[1] == 'injection_rejected'
    big = _zip(tmp_path, 'zbig', {'skill.md': 'x' * (import_guard.MAX_SKILL_MD_BYTES + 1),
                                  'tool.schema.json': GOOD_SCHEMA})
    assert import_guard.scan_package(big)[1] == 'injection_rejected'
    bad = tmp_path / 'pkg' / 'bad.zip'
    bad.write_bytes(b'not a zip')
    assert import_guard.scan_package(str(bad))[1] == 'invalid_package'


# ------------------------------------------------------------- review_package

def test_review_ok_new_package(mgr, tmp_path):
    src = _pkg(tmp_path, 'beta')
    rep = import_guard.review_package(src, mgr.base)
    assert rep['ok'] is True and rep['name'] == 'beta' and rep['version'] == '1.0.0'
    assert set(rep['files']) == {'skill.md', 'tool.schema.json'}
    assert rep['checks']['injection']['ok'] is True
    assert rep['checks']['manifest']['present'] is False and rep['checks']['manifest']['ok'] is None
    assert 'sandbox' in rep['checks'] and rep['checks']['access_default'] == 'READ'
    # новый пакет: diff показывает все файлы как добавленные (review ДО установки), changed=True
    assert rep['changed'] is True and '+++ b/skill.md' in rep['diff'] and rep['signed'] is False


def test_review_signed_manifest_ok_and_tamper_fail_closed(mgr, tmp_path, monkeypatch):
    _stub_sandbox(monkeypatch, {'ok': True, 'reason': 'ok', 'signer': 'sb', 'hash': None})
    src = _pkg(tmp_path, 'signed-one')
    mkt = Marketplace(mgr.base)
    s = mkt.sign_package(src, 'k1')
    assert s['success'] is True
    rep = import_guard.review_package(src, mgr.base)
    assert rep['ok'] is True and rep['signed'] is True
    assert rep['checks']['manifest']['present'] is True and rep['checks']['manifest']['ok'] is True
    assert rep['checks']['manifest']['signer'] == 'k1'
    # tamper: подмена skill.md после подписи → hash_mismatch, fail closed
    with open(os.path.join(src, 'skill.md'), 'a', encoding='utf-8') as f:
        f.write('\n# tampered\n')
    rep2 = import_guard.review_package(src, mgr.base)
    assert rep2['ok'] is False and rep2['code'] == 'hash_mismatch'


def test_review_sandbox_unavailable_fail_closed(mgr, tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, 'core.sandbox', None)
    src = _pkg(tmp_path, 'nosbx')
    rep = import_guard.review_package(src, mgr.base)
    assert rep['ok'] is False and rep['code'] == 'sandbox_unavailable'


def test_review_invalid_contract_fail_closed(mgr, tmp_path):
    src = _pkg(tmp_path, 'broken', md='no frontmatter')
    rep = import_guard.review_package(src, mgr.base)
    assert rep['ok'] is False and rep['code'] == 'invalid_skill' and rep['errors']


# ------------------------------------------------------------- manager: preview → import (review_token) → verify

def test_preview_issues_token_import_consumes_single_use(mgr, tmp_path):
    src = _pkg(tmp_path, 'gamma')
    p = mgr.preview_import(src)
    assert p['success'] is True and p['name'] == 'gamma' and p['review_token'] and p['review_token_ttl'] == 900
    assert p['changed'] is True and '+++ b/skill.md' in p['diff'] and p['checks']['injection']['ok'] is True
    r = mgr.import_package(src, review_token=p['review_token'])
    assert r['success'] is True and r['name'] == 'gamma' and r['rev']
    assert r['entry']['rev'] == r['rev'] and r['entry']['revs'] == [r['rev']]
    assert r['entry']['signed'] is False and r['entry']['content_hash']
    # single-use: replay → review_token_invalid
    r2 = mgr.import_package(src, review_token=p['review_token'])
    assert r2['success'] is False and r2['code'] == 'review_token_invalid'
    # чужой token → review_token_invalid
    r3 = mgr.import_package(src, review_token='bogus')
    assert r3['success'] is False and r3['code'] == 'review_token_invalid'


def test_import_without_token_backward_compat_and_reimport_diff(mgr, tmp_path):
    src = _pkg(tmp_path, 'delta')
    r = mgr.import_package(src)
    assert r['success'] is True and 'rev' in r['entry']
    src2 = _pkg(tmp_path, 'delta', md=GOOD_MD.format(name='delta').replace('# delta', '# delta v2'))
    p = mgr.preview_import(src2)
    assert p['success'] is True and p['changed'] is True and '# delta v2' in p['diff']
    r2 = mgr.import_package(src2, review_token=p['review_token'])
    assert r2['success'] is True and '# delta v2' in r2['diff']
    assert r2['entry']['revs'][-1] == r2['rev'] and len(r2['entry']['revs']) == 2


def test_import_fail_closed_sandbox_unavailable(mgr, tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, 'core.sandbox', None)
    src = _pkg(tmp_path, 'nosbx2')
    r = mgr.import_package(src)
    assert r['success'] is False and r['code'] == 'sandbox_unavailable'
    assert mgr.get('nosbx2') is None


def test_import_zip_and_injection(mgr, tmp_path):
    z = _zip(tmp_path, 'zeta', {'skill.md': GOOD_MD.format(name='zeta'), 'tool.schema.json': GOOD_SCHEMA})
    r = mgr.import_package(z)
    assert r['success'] is True and r['name'] == 'zeta'
    zbad = _zip(tmp_path, 'zeta-bad', {'skill.md': GOOD_MD.format(name='zeta-bad'),
                                       'tool.schema.json': GOOD_SCHEMA, 'evil.py': 'x'})
    r = mgr.import_package(zbad)
    assert r['success'] is False and r['code'] == 'injection_rejected'
    assert mgr.get('zeta-bad') is None


def test_validate_installed_ok_then_tamper(mgr, tmp_path):
    src = _pkg(tmp_path, 'eta')
    assert mgr.import_package(src)['success'] is True
    v = mgr.validate_installed('eta')
    assert v['success'] is True and v['ok'] is True and v['indexed'] is True and v['rev']
    assert v['mismatches'] == {}
    # tamper на диске → mismatch (fail closed report)
    with open(os.path.join(mgr.skill_path('eta'), 'skill.md'), 'a', encoding='utf-8') as f:
        f.write('\n# tampered\n')
    v2 = mgr.validate_installed('eta')
    assert v2['ok'] is False and 'skill.md' in v2['mismatches']
    assert mgr.validate_installed('missing')['code'] == 'not_found'


def test_imported_skill_default_access_read(mgr, tmp_path):
    src = _pkg(tmp_path, 'theta')
    assert mgr.import_package(src)['success'] is True
    mgr.reload()
    rec = mgr.get('theta')
    assert rec is not None and rec.imported is True
    caps = {c['id']: c for c in mgr.capabilities()}
    # plugin manager недоступен в юнит-тесте → level None; imported → default READ (минимальный)
    assert caps['theta.read']['access'] == 'READ'
    # R-067 fix (doc-vs-code, только core/skills/**): level — нормализованный класс, не строка permission
    assert 'level' in caps['theta.read']
    # локально созданный (не импорт) — без default READ
    md = GOOD_MD.format(name='local-one')
    assert mgr.create_skill('local-one', md, GOOD_SCHEMA)['success'] is True
    mgr.reload()
    caps2 = {c['id']: c for c in mgr.capabilities()}
    assert caps2['local-one.read']['access'] is None
    assert mgr.get('local-one').imported is False


def test_signed_local_import_via_manifest(mgr, tmp_path, monkeypatch):
    _stub_sandbox(monkeypatch, {'ok': True, 'reason': 'ok', 'signer': 'sb', 'hash': None})
    src = _pkg(tmp_path, 'signed-two')
    assert Marketplace(mgr.base).sign_package(src, 'k2')['success'] is True
    r = mgr.import_package(src)
    assert r['success'] is True and r['entry']['signed'] is True
    assert r['entry']['manifest_hash'] and r['checks']['manifest']['ok'] is True


# ------------------------------------------------------------- e2e REST

class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def _build_app():
    app = FastAPI(title='drmAIcu skills import e2e')
    app.middleware('http')(local_origin_guard)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture()
def client(tmp_path):
    mgr = SkillManager(str(tmp_path), skills_dir=str(tmp_path / 'skills'))
    old = skills_manager_mod._manager
    skills_manager_mod.set_skill_manager(mgr)
    yield TestClient(_build_app(), base_url='http://localhost:8080'), mgr, tmp_path
    skills_manager_mod.set_skill_manager(old)


def test_import_preview_requires_origin(client):
    cl, _mgr, _tp = client
    r = cl.post('/api/skills/import/preview', json={'source': '/tmp/x'})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    r = cl.post('/api/skills/import', json={'source': '/tmp/x'})
    assert r.status_code == 403


def test_preview_import_verify_flow_e2e(client):
    cl, mgr, tmp_path = client
    src = _pkg(tmp_path, 'e2e-skill')
    r = cl.post('/api/skills/import/preview', json={'source': src}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['name'] == 'e2e-skill' and data['review_token']
    assert data['checks']['injection']['ok'] is True and data['checks']['access_default'] == 'READ'
    tok = data['review_token']
    # import без token — ок (backward compat); с token — single-use
    r = cl.post('/api/skills/import', json={'source': src, 'review_token': 'wrong'}, headers=GOOD_ORIGIN)
    assert r.status_code == 422 and r.json()['code'] == 'review_token_invalid'
    r = cl.post('/api/skills/import', json={'source': src, 'review_token': tok}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True and r.json()['rev']
    assert r.json()['entry']['revs'] == [r.json()['rev']]
    r = cl.post('/api/skills/import', json={'source': src, 'review_token': tok}, headers=GOOD_ORIGIN)
    assert r.status_code == 422 and r.json()['code'] == 'review_token_invalid'
    # verify установленного
    v = cl.get('/api/skills/e2e-skill/verify')
    assert v.status_code == 200 and v.json()['ok'] is True and v.json()['indexed'] is True
    # tamper → verify ok=False
    with open(os.path.join(mgr.skill_path('e2e-skill'), 'tool.schema.json'), 'a', encoding='utf-8') as f:
        f.write(' ')
    v2 = cl.get('/api/skills/e2e-skill/verify')
    assert v2.json()['ok'] is False and 'tool.schema.json' in v2.json()['mismatches']
    assert cl.get('/api/skills/nope/verify').status_code == 404
    # injection через REST
    src_bad = _pkg(tmp_path, 'e2e-bad', extra={'shell.py': 'import os'})
    r = cl.post('/api/skills/import', json={'source': src_bad}, headers=GOOD_ORIGIN)
    assert r.status_code == 422 and r.json()['code'] == 'injection_rejected'


def test_no_publication_surface_still_closed():
    """ADR-07: в api/routes_skills нет marketplace/publish/remote-эндпоинтов (lane14 не добавляет)."""
    import api.routes_skills as rs
    paths = {route.path for route in rs.router.routes}
    assert not any('marketplace' in p or 'publish' in p or 'remote' in p for p in paths)
    assert '/api/skills/import' in paths and '/api/skills/import/preview' in paths
    assert '/api/skills/{name}/verify' in paths
