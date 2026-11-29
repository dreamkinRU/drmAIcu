# -*- coding: utf-8 -*-
"""Lane18 SCREEN-UIA (issue #138, R-085 / SCR-01): тесты аудита UIA/pywinauto — core/screen/uia_audit.py + REST api/routes_screen_auto.py.

UIA — fake-клиент (client_factory), без реальной машины/Windows: дерево окон → матрица «приложение → доступно»
(yes/partial/no), vision_fallback-флаги, рекомендации, redaction (SEC-02), запись data/screen/uia_audit.json (tmp_path).
e2e REST (slim-окружение, как tests/test_screen_auto_api.py): GET /api/screen-auto/uia/audit,
POST /api/screen-auto/uia/audit/run — без Origin → 403 origin_required, с loopback-Origin → 200; без comtypes → 503.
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
from core import obs as _obs  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
import core.screen as _screen  # noqa: E402
from core.screen import uia_audit as _uia  # noqa: E402
from api import routes_screen_auto as _rsa  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

_REAL_FACTORY = _uia._default_client_factory  # до monkeypatch в fixture


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu screen-auto uia e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


class FakeRect:
    def __init__(self, l, t, r, b):
        self.left, self.top, self.right, self.bottom = l, t, r, b


class FakeEl:
    def __init__(self, name='', automation_id='', class_name='', control_type=50031, pid=0,
                 children=(), rect=None, fail=False):
        self.CurrentName = name
        self.CurrentAutomationId = automation_id
        self.CurrentClassName = class_name
        self.CurrentControlType = control_type
        self.CurrentProcessId = pid
        self.CurrentBoundingRectangle = rect or FakeRect(0, 0, 100, 100)
        self._children = list(children)
        self._fail = fail

    def FindAll(self, scope, cond):
        if self._fail:
            raise RuntimeError('access denied')
        return list(self._children)


class FakeClient:
    def __init__(self, root):
        self._root = root

    def GetRootElement(self):
        return self._root

    def CreateTrueCondition(self):
        return object()


def make_tree():
    """root → 3 окна: Notepad (button+edit → yes), AppX (только text → partial), Broken (enumeration падает → no)."""
    notepad = FakeEl(name='Блокнот — заметки.txt', class_name='Notepad', control_type=50030, pid=4321,
                     children=[
                         FakeEl(name='Текст документа', class_name='Edit', control_type=50004, pid=4321),
                         FakeEl(name='Сохранить', automation_id='saveBtn', class_name='Button', control_type=50000, pid=4321),
                         FakeEl(name='token: abc123', class_name='Button', control_type=50000, pid=4321),
                     ], rect=FakeRect(0, 0, 800, 600))
    appx = FakeEl(name='AppX', class_name='Chrome_WidgetWin_1', control_type=50030, pid=999,
                  children=[FakeEl(name='просто текст', class_name='TextBlock', control_type=50020, pid=999)],
                  rect=FakeRect(0, 0, 1024, 768))
    broken = FakeEl(name='BrokenApp', class_name='Win32', control_type=50030, pid=1, fail=True)
    root = FakeEl(name='Desktop', class_name='Progman', control_type=50033,
                  children=[notepad, appx, broken])
    return FakeClient(root)


def fake_factory():
    return make_tree()


# ---------------------------------------------------------------------------
# unit: probe / walk / audit matrix
# ---------------------------------------------------------------------------

def test_probe_backends_lazy_no_side_effects():
    probe = _uia.probe_backends()
    assert probe['platform'] == sys.platform
    assert set(probe) == {'platform', 'comtypes', 'pywinauto', 'win32api', 'psutil'}
    if sys.platform != 'win32':
        assert probe['comtypes'] is False and probe['win32api'] is False


def test_run_audit_requires_uia_without_factory_on_non_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(_uia, '_default_client_factory', _REAL_FACTORY)  # снять fake из autouse-fixture
    if sys.platform == 'win32' and _uia.probe_backends()['comtypes']:
        pytest.skip('на Windows с comtypes нужен реальный клиент')
    with pytest.raises(_uia.UIAUnavailable):
        _uia.run_audit(base_dir=str(tmp_path))


def test_run_audit_matrix_yes_partial_no(tmp_path):
    _obs.reset()
    report = _uia.run_audit(base_dir=str(tmp_path), client_factory=fake_factory)
    assert report['kind'] == 'uia-audit' and report['schema_version'] == 1
    apps = {a['title']: a for a in report['apps']}
    assert set(apps) == {'Блокнот — заметки.txt', 'AppX', 'BrokenApp'}
    assert apps['Блокнот — заметки.txt']['accessible'] == 'yes'
    assert apps['Блокнот — заметки.txt']['interactive'] == {'Edit': 1, 'Button': 2}
    assert apps['Блокнот — заметки.txt']['vision_fallback'] is False
    assert apps['AppX']['accessible'] == 'partial' and apps['AppX']['vision_fallback'] is True
    assert apps['BrokenApp']['accessible'] == 'no' and apps['BrokenApp']['error']
    s = report['summary']
    assert s['apps_total'] == 3 and s['accessible_yes'] == 1 and s['accessible_partial'] == 1 and s['accessible_no'] == 1
    assert len(report['recommendations']) >= 3
    assert any('vision-fallback' in r for r in report['recommendations'])
    # отчёт записан в data/screen/uia_audit.json (tmp) и читается обратно
    path = os.path.join(str(tmp_path), 'uia_audit.json')
    assert os.path.isfile(path)
    loaded = _uia.load_audit(base_dir=str(tmp_path))
    assert loaded['summary']['apps_total'] == 3
    # journal + obs
    rows = _screen.journal_read(limit=10, base_dir=str(tmp_path))
    assert rows and rows[-1]['kind'] == 'uia_audit'
    snap = _obs.snapshot_metrics()
    assert snap['counters'].get('screen.uia.audit:platform=%s,result=ok' % sys.platform) == 1


def test_run_audit_redaction_sec02(tmp_path):
    report = _uia.run_audit(base_dir=str(tmp_path), client_factory=fake_factory)
    raw = json.dumps(report, ensure_ascii=False)
    assert 'abc123' not in raw and '***' in raw  # 'token: abc123' → redacted


def test_run_audit_targets_filter(tmp_path):
    report = _uia.run_audit(base_dir=str(tmp_path), client_factory=fake_factory, targets=['блокнот'])
    assert report['summary']['apps_total'] == 1
    assert report['apps'][0]['title'].startswith('Блокнот')


def test_run_audit_max_nodes_cap(tmp_path):
    report = _uia.run_audit(base_dir=str(tmp_path), client_factory=fake_factory, max_nodes=2)
    for app in report['apps']:
        assert app['nodes_scanned'] <= 2
    assert report['limits']['max_nodes'] == 2


def test_audit_status_read_only(tmp_path):
    st = _uia.audit_status(base_dir=str(tmp_path))
    assert st['report_available'] is False and st['report_path'] == 'uia_audit.json'
    _uia.run_audit(base_dir=str(tmp_path), client_factory=fake_factory)
    st = _uia.audit_status(base_dir=str(tmp_path))
    assert st['report_available'] is True and st['summary']['apps_total'] == 3
    assert st['report_at']


def test_walk_yields_elements_read_only():
    from core.screen.automation import UIABackend
    uia = UIABackend(max_depth=3, max_nodes=50, client=make_tree())
    els = list(uia.walk())
    names = [e['name'] for e in els]
    assert 'Desktop' in names and 'Сохранить' in names
    assert all('depth' in e and 'control_type' in e for e in els)
    assert els[0]['control_type'] == 50033


# ---------------------------------------------------------------------------
# e2e REST (slim-app, как test_screen_auto_api)
# ---------------------------------------------------------------------------

@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    _obs.reset()
    monkeypatch.setattr(_screen, 'SCREEN_DIR', str(tmp_path))
    monkeypatch.setattr(_uia, '_default_client_factory', fake_factory)
    yield tmp_path


def test_uia_routes_registered():
    paths = {r.path for r in _rsa.router.routes}
    assert '/api/screen-auto/uia/audit' in paths
    assert '/api/screen-auto/uia/audit/run' in paths


def test_uia_audit_get_read_only(client):
    r = client.get('/api/screen-auto/uia/audit')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['report_available'] is False
    assert 'comtypes' in data['backends'] and data['report'] is None


def test_uia_audit_run_requires_origin(client):
    r = client.post('/api/screen-auto/uia/audit/run', json={})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'


def test_uia_audit_run_ok_and_cached(client, _isolate):
    tmp_path = _isolate
    r = client.post('/api/screen-auto/uia/audit/run', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    report = r.json()['report']
    assert report['summary']['apps_total'] == 3
    assert os.path.isfile(os.path.join(str(tmp_path), 'uia_audit.json'))
    g = client.get('/api/screen-auto/uia/audit')
    assert g.json()['report_available'] is True and g.json()['summary']['accessible_yes'] == 1
    assert g.json()['report']['apps'][0]['process']


def test_uia_audit_run_targets_and_invalid(client):
    r = client.post('/api/screen-auto/uia/audit/run', json={'targets': ['appx']}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['report']['summary']['apps_total'] == 1
    r_bad = client.post('/api/screen-auto/uia/audit/run', json={'targets': 'nope'}, headers=GOOD_ORIGIN)
    assert r_bad.status_code == 400 and r_bad.json()['code'] == 'invalid_params'


def test_uia_audit_run_unavailable_503(client, monkeypatch):
    def _boom():
        raise _uia.UIAUnavailable('no comtypes on linux')
    monkeypatch.setattr(_uia, '_default_client_factory', _boom)
    r = client.post('/api/screen-auto/uia/audit/run', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 503 and r.json()['code'] == 'uia_unavailable'
