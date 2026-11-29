# -*- coding: utf-8 -*-
"""Lane23 SCREEN-GUARD (issue #148): R-089 / SCR-05 наблюдаемый READ-режим — core/screen/uia_audit.read_context + REST.

Unit: read_context на fake-UIA-клиенте (Windows-эмуляция не нужна): список окон + UIA-дерево активного окна,
redaction sensitive-полей (пароли → '***', guardrails) и SEC-02 секретов, read-only (никаких Invoke/SetValue —
fake-элемент роняет AssertionError на mutating-вызов), фильтр window, лимиты max_nodes, UIAUnavailable без фабрики.
e2e REST (slim-окружение): GET /api/screen/context read-only (без Origin → 200, correlation_id), 503 uia_unavailable.
UI-контракт: ScreenTab.tsx секции R-088/R-089, типы в src/types/index.ts.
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

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

_REAL_FACTORY = _uia._default_client_factory

_MUTATING = {'Invoke', 'SetValue', 'Select', 'Toggle', 'Expand', 'Collapse', 'ScrollIntoView', 'SetFocus'}


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu screen read-context e2e')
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
                 children=(), rect=None):
        self.CurrentName = name
        self.CurrentAutomationId = automation_id
        self.CurrentClassName = class_name
        self.CurrentControlType = control_type
        self.CurrentProcessId = pid
        self.CurrentBoundingRectangle = rect or FakeRect(0, 0, 100, 100)
        self._children = list(children)

    def __getattr__(self, name):
        if name in _MUTATING:
            raise AssertionError('mutating UIA call in READ-mode: %s' % name)
        raise AttributeError(name)

    def FindAll(self, scope, cond):
        return list(self._children)


class FakeClient:
    def __init__(self, root):
        self._root = root

    def GetRootElement(self):
        return self._root

    def CreateTrueCondition(self):
        return object()


def make_tree():
    """root → окна: Блокнот (edit + save + PasswordBox + token-узел), AppX, Credential UI."""
    notepad = FakeEl(name='Блокнот — заметки.txt', class_name='Notepad', control_type=50030, pid=4321,
                     children=[
                         FakeEl(name='Текст документа', class_name='Edit', control_type=50004, pid=4321),
                         FakeEl(name='Сохранить', automation_id='saveBtn', class_name='Button', control_type=50000, pid=4321),
                         FakeEl(name='Пароль', automation_id='PasswordBox', class_name='Edit', control_type=50004, pid=4321),
                         FakeEl(name='token: abc123xyz', class_name='Text', control_type=50020, pid=4321),
                     ], rect=FakeRect(0, 0, 800, 600))
    appx = FakeEl(name='AppX', class_name='Chrome_WidgetWin_1', control_type=50030, pid=999,
                  children=[FakeEl(name='просто текст', class_name='TextBlock', control_type=50020, pid=999)],
                  rect=FakeRect(0, 0, 1024, 768))
    cred = FakeEl(name='Credential UI', class_name='Credential Dialog Xaml', control_type=50030, pid=777,
                  children=[FakeEl(name='Введите пароль', automation_id='PasswordEntry', class_name='Edit',
                                   control_type=50004, pid=777)], rect=FakeRect(0, 0, 400, 300))
    root = FakeEl(name='Desktop', class_name='Progman', control_type=50033,
                  children=[notepad, appx, cred])
    return FakeClient(root)


def fake_factory():
    return make_tree()


@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    _obs.reset()
    monkeypatch.setattr(_screen, 'SCREEN_DIR', str(tmp_path))
    monkeypatch.setattr(_uia, '_default_client_factory', fake_factory)
    yield tmp_path


# ---------------------------------------------------------------------------
# unit: read_context
# ---------------------------------------------------------------------------

def test_read_context_windows_active_and_tree(_isolate):
    ctx = _uia.read_context(base_dir=str(_isolate), client_factory=fake_factory)
    assert ctx['kind'] == 'screen-context' and ctx['schema_version'] == 1 and ctx['read_only'] is True
    titles = [w['title'] for w in ctx['windows']]
    assert titles == ['Блокнот — заметки.txt', 'AppX', 'Credential UI']
    assert ctx['windows'][0]['active'] is True and ctx['windows'][1]['active'] is False
    assert ctx['active_window'] == 'Блокнот — заметки.txt'  # non-win32: foreground недоступен → первое окно
    assert ctx['windows'][0]['process'] == 'pid:4321' or ctx['windows'][0]['process']
    tree_names = [n['name'] for n in ctx['tree']]
    assert 'Блокнот — заметки.txt' in tree_names and 'Сохранить' in tree_names
    assert ctx['limits']['tree'] is True and ctx['elapsed_ms'] >= 0


def test_read_context_redacts_password_and_secrets(_isolate):
    ctx = _uia.read_context(base_dir=str(_isolate), client_factory=fake_factory)
    raw = json.dumps(ctx, ensure_ascii=False)
    assert 'abc123xyz' not in raw  # SEC-02 redaction
    pwd = [n for n in ctx['tree'] if n.get('automation_id') == '***' or n.get('sensitive')]
    assert pwd and all(n['sensitive'] is True and n['name'] == '***' for n in pwd)
    assert 'Пароль' not in raw and 'PasswordBox' not in raw  # sensitive-поле → '***'
    assert any(n['name'] == 'Сохранить' and n['sensitive'] is False for n in ctx['tree'])


def test_read_context_no_tree(_isolate):
    ctx = _uia.read_context(base_dir=str(_isolate), client_factory=fake_factory, include_tree=False)
    assert ctx['tree'] == [] and ctx['limits']['tree'] is False and len(ctx['windows']) == 3


def test_read_context_window_filter(_isolate):
    ctx = _uia.read_context(base_dir=str(_isolate), client_factory=fake_factory, window='appx')
    assert ctx['tree'] and ctx['tree'][0]['name'] == 'AppX'
    assert any(n['name'] == 'просто текст' for n in ctx['tree'])


def test_read_context_max_nodes_truncation(_isolate):
    ctx = _uia.read_context(base_dir=str(_isolate), client_factory=fake_factory, max_nodes=2, max_depth=6)
    assert len(ctx['tree']) <= 2 and ctx['tree_truncated'] is True


def test_read_context_unavailable_without_factory(_isolate, monkeypatch):
    monkeypatch.setattr(_uia, '_default_client_factory', _REAL_FACTORY)
    if sys.platform == 'win32' and _uia.probe_backends()['comtypes']:
        pytest.skip('на Windows с comtypes нужен реальный клиент')
    with pytest.raises(_uia.UIAUnavailable):
        _uia.read_context(base_dir=str(_isolate))


def test_read_context_obs_and_journal(_isolate):
    _uia.read_context(base_dir=str(_isolate), client_factory=fake_factory, correlation_id='cid-test-1')
    snap = _obs.snapshot_metrics()
    assert snap['counters'].get('screen.context.runs:platform=%s,result=ok' % sys.platform) == 1
    assert 'screen.context.last_ms' in snap['gauges'] and 'screen.context.nodes.last' in snap['gauges']
    ev = _obs.query(limit=10, search='screen.context')
    assert ev and ev[-1].get('correlation_id') == 'cid-test-1'
    rows = _screen.journal_read(limit=10, base_dir=str(_isolate))
    assert rows and rows[-1]['kind'] == 'screen_context' and rows[-1]['windows'] == 3


# ---------------------------------------------------------------------------
# e2e REST: GET /api/screen/context (read-only)
# ---------------------------------------------------------------------------

def test_context_route_registered():
    from api.routes_screen import router
    paths = {r.path for r in router.routes}
    assert '/api/screen/context' in paths


def test_context_read_only_no_origin_needed(client):
    r = client.get('/api/screen/context')
    assert r.status_code == 200  # read-only: без Origin
    data = r.json()
    assert data['success'] is True and data['correlation_id']
    ctx = data['context']
    assert ctx['kind'] == 'screen-context' and ctx['read_only'] is True
    assert len(ctx['windows']) == 3 and ctx['active_window'] == 'Блокнот — заметки.txt'
    assert ctx['tree'] and any(n['sensitive'] for n in ctx['tree'])
    raw = json.dumps(data, ensure_ascii=False)
    assert 'abc123xyz' not in raw and 'PasswordBox' not in raw


def test_context_params_and_no_tree(client):
    r = client.get('/api/screen/context?tree=false&max_windows=2')
    assert r.status_code == 200
    ctx = r.json()['context']
    assert ctx['tree'] == [] and len(ctx['windows']) == 2 and ctx['limits']['max_windows'] == 2
    r = client.get('/api/screen/context?window=appx&max_depth=2&max_nodes=50')
    assert r.status_code == 200 and r.json()['context']['tree'][0]['name'] == 'AppX'


def test_context_unavailable_503(client, monkeypatch):
    def _boom():
        raise _uia.UIAUnavailable('no comtypes on linux')
    monkeypatch.setattr(_uia, '_default_client_factory', _boom)
    r = client.get('/api/screen/context')
    assert r.status_code == 503 and r.json()['code'] == 'uia_unavailable'


# ---------------------------------------------------------------------------
# UI/доки контракт (source-level, как tests/test_sandbox_ui.py)
# ---------------------------------------------------------------------------

def test_ui_and_types_contract():
    tab = open(os.path.join(BASE, 'src/components/tabs/ScreenTab.tsx'), encoding='utf-8').read()
    assert '/api/screen/context' in tab and 'R-089' in tab
    assert '/api/screen-auto/guardrails' in tab and 'R-088' in tab
    types = open(os.path.join(BASE, 'src/types/index.ts'), encoding='utf-8').read()
    assert 'ScreenGuardrailsPolicy' in types and 'ScreenContextResponse' in types
    assert 'ScreenGuardrailsCheckResponse' in types
    doc = open(os.path.join(BASE, 'docs/SCREEN_AUTOMATION.md'), encoding='utf-8').read()
    assert 'R-088' in doc and 'R-089' in doc
