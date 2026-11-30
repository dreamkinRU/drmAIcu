# -*- coding: utf-8 -*-
"""Lane22 SCREEN-UIA2 (issue #147, R-087 / SCR-03 UIA-02): тесты UIA-first действий — core/screen/uia_actions.py + REST api/routes_screen_auto.py.

UIA/input/index — фейки (без реальной машины/Windows/моделей): UIA-first резолв (vision-index needle → UIA element → Invoke/Value pattern),
vision-fallback (index bbox_abs → koordinаты; пустой индекс обновляется через capture+vision), dry-run, rate limit,
password-field / system-dialog heuristics, journal без текста ввода (SEC-02), capabilities screen.uia.* через настоящий
CapabilityGateway (WRITE → confirmation_required → token → done, single-use). e2e REST (slim-окружение как
tests/test_screen_auto_api.py): origin-guard 403 без Origin, resolve/action с loopback-Origin.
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
from api import routes_screen_auto as _rsa  # noqa: E402
from core import obs as _obs  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
import core.screen as _screen  # noqa: E402
from core.screen import index as _index  # noqa: E402
from core.screen import uia_actions as _ua  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

W, H = 100, 50
PNG = b'\x89PNG-fake'

CONTOUR = {
    'summary': 'Окно Блокнота',
    'active_window': 'Блокнот — заметки.txt',
    'elements': [
        {'label': 'Сохранить', 'role': 'button', 'bbox': [0.5, 0.5, 0.9, 0.9], 'text': 'Сохранить', 'state': 'active'},
    ],
    'notable_states': [],
}

RES_LOW = {'ram': {'supported': True, 'used_gb': 4.0, 'total_gb': 16.0},
           'vram': {'supported': True, 'used_gb': 1.0, 'total_gb': 16.0, 'gpus': 1}}


def fake_capture(monitor=0):
    return {'png': PNG, 'width': W, 'height': H, 'at': '2026-11-29T12:00:00.000Z',
            'monitor': int(monitor or 0), 'backend': 'fake', 'bytes': len(PNG), 'cache_path': None}


def fake_vision(image_png, prompt, model=None):
    return {'text': json.dumps(CONTOUR, ensure_ascii=False), 'elements': CONTOUR['elements'],
            'model': 'qwen2-vl-fake', 'vram_mb': 1000, 'tier': 'small'}


# --- fakes: input / UIA --------------------------------------------------------


class FakeInput:
    name = 'fake-input'

    def __init__(self):
        self.calls = []

    def size(self):
        return (1920, 1080)

    def click(self, x, y, button='left'):
        self.calls.append(('click', x, y, button))

    def double_click(self, x, y, button='left'):
        self.calls.append(('double_click', x, y, button))

    def move(self, x, y):
        self.calls.append(('move', x, y))

    def typewrite(self, text, interval=0.01):
        self.calls.append(('type', len(text), interval))

    def hotkey(self, keys):
        self.calls.append(('hotkey', tuple(keys)))

    def press(self, key):
        self.calls.append(('press', key))


class FakeRect:
    def __init__(self, l, t, r, b):
        self.left, self.top, self.right, self.bottom = l, t, r, b


class FakePattern:
    def __init__(self, log, kind):
        self._log = log
        self._kind = kind

    def Invoke(self):
        self._log.append(('invoke', self._kind))

    def SetValue(self, text):
        self._log.append(('set_value', self._kind, len(text)))


class FakeEl:
    def __init__(self, log, name='', automation_id='', class_name='', control_type=50031, pid=0,
                 children=(), rect=None, patterns=()):
        self._log = log
        self.CurrentName = name
        self.CurrentAutomationId = automation_id
        self.CurrentClassName = class_name
        self.CurrentControlType = control_type
        self.CurrentProcessId = pid
        self.CurrentBoundingRectangle = rect or FakeRect(0, 0, 10, 10)
        self._children = list(children)
        self._patterns = {pid: FakePattern(log, 'p%d' % pid) for pid in patterns}

    def FindAll(self, scope, cond):
        return list(self._children)

    def GetCurrentPattern(self, pid):
        if pid not in self._patterns:
            raise RuntimeError('pattern not supported')
        return self._patterns[pid]

    def SetFocus(self):
        self._log.append(('focus', self.CurrentName))


class FakeUiaClient:
    def __init__(self, root):
        self._root = root

    def GetRootElement(self):
        return self._root

    def CreateTrueCondition(self):
        return object()


def make_uia_client(log):
    save = FakeEl(log, name='Сохранить', automation_id='saveBtn', class_name='Button', control_type=50000,
                  pid=4321, rect=FakeRect(100, 100, 200, 140), patterns=(10000,))
    edit = FakeEl(log, name='Текст документа', automation_id='docEdit', class_name='Edit', control_type=50004,
                  pid=4321, rect=FakeRect(0, 200, 800, 600), patterns=(10002,))
    pwd = FakeEl(log, name='Пароль', automation_id='passwordBox', class_name='Edit', control_type=50004,
                 pid=4321, rect=FakeRect(0, 0, 300, 40), patterns=(10002,))
    plain = FakeEl(log, name='Кнопка без паттерна', automation_id='plainBtn', class_name='Button',
                   control_type=50000, pid=4321, rect=FakeRect(300, 100, 400, 140))
    notepad = FakeEl(log, name='Блокнот — заметки.txt', class_name='Notepad', control_type=50030, pid=4321,
                     children=[save, edit, pwd, plain], rect=FakeRect(0, 0, 800, 600))
    dlg_ok = FakeEl(log, name='OK', class_name='#32770', control_type=50000, pid=777,
                    rect=FakeRect(400, 300, 500, 340), patterns=(10000,))
    dlg_win = FakeEl(log, name='Системный диалог', class_name='#32770', control_type=50030, pid=777,
                     children=[dlg_ok], rect=FakeRect(350, 250, 550, 400))
    root = FakeEl(log, name='Desktop', class_name='Progman', control_type=50033,
                  children=[notepad, dlg_win], rect=FakeRect(0, 0, 1920, 1080))
    return FakeUiaClient(root)


def make_indexer(tmp_path, with_doc=True):
    idx = _index.ScreenIndexer(base_dir=str(tmp_path), resources_fn=lambda: RES_LOW)
    if with_doc:
        doc = {
            'schema_version': 1, 'kind': 'screen-index', 'at': '2026-11-29T12:00:00.000Z', 'monitor': 0,
            'shot': {'width': W, 'height': H, 'at': '2026-11-29T12:00:00.000Z', 'backend': 'fake'},
            'model': 'qwen2-vl-fake', 'tier': 'small', 'vram_mb': 1000, 'vram_usage': 0.1,
            'router': {}, 'elapsed_ms': 10.0, 'summary': 'Окно Блокнота', 'active_window': 'Блокнот',
            'notable_states': [],
            'elements': [{'label': 'Сохранить', 'role': 'button', 'bbox': [0.5, 0.5, 0.9, 0.9],
                          'bbox_abs': [50, 25, 90, 45], 'text': 'Сохранить', 'state': 'active'}],
            'prompt_chars': 100,
        }
        entries = os.path.join(str(tmp_path), 'index', 'entries')
        os.makedirs(entries, exist_ok=True)
        _screen._atomic_write_json(os.path.join(str(tmp_path), 'index', 'latest.json'), doc)
    return idx


def make_actions(tmp_path, uia_client='default', with_index_doc=True, config=None, now=None):
    log = []
    client = make_uia_client(log) if uia_client == 'default' else uia_client
    inp = FakeInput()
    acts = _ua.UIAActions(
        input_backend=inp,
        uia_client=client,
        indexer=make_indexer(tmp_path, with_doc=with_index_doc),
        capture_fn=fake_capture,
        vision_fn=fake_vision,
        base_dir=str(tmp_path),
        config=dict({'min_interval_sec': 0, 'max_per_minute': 30, 'index_refresh': True}, **(config or {})),
        now_fn=(lambda: now['t']) if now is not None else None,
    )
    return acts, inp, log


@pytest.fixture(autouse=True)
def _clean_obs():
    _obs.reset()
    yield


# ---------------------------------------------------------------------------
# unit: validation / heuristics
# ---------------------------------------------------------------------------


def test_validate_rules():
    assert _ua.validate_uia_params('fly', {}) != []
    assert any('x/y or target' in e for e in _ua.validate_uia_params('click', {}))
    assert _ua.validate_uia_params('click', {'x': 1, 'y': 2}) == []
    assert _ua.validate_uia_params('click', {'target': 'OK'}) == []
    errs = _ua.validate_uia_params('click', {'x': 9999, 'y': 1}, width=1920, height=1080)
    assert any('out of screen bounds' in e for e in errs)
    assert any('text required' in e for e in _ua.validate_uia_params('type', {}))
    assert any('too long' in e for e in _ua.validate_uia_params('type', {'text': 'x' * 2001}))
    assert any('allowlist' in e for e in _ua.validate_uia_params('hotkey', {'keys': ['ctrl', 'rm -rf']}))
    assert _ua.validate_uia_params('hotkey', {'keys': ['ctrl', 's']}) == []
    assert any('autonomous' in e for e in _ua.validate_uia_params('click', {'x': 1, 'y': 1, 'autonomous': True}))


def test_password_and_dialog_heuristics():
    assert _ua.is_password_field({'name': 'Пароль', 'automation_id': 'passwordBox'})
    assert _ua.is_password_field({'automation_id': 'pwdInput'})
    assert not _ua.is_password_field({'name': 'Логин'})
    assert _ua.is_system_dialog({'class_name': '#32770'})
    assert _ua.is_system_dialog({}, process='consent.exe')
    assert not _ua.is_system_dialog({'class_name': 'Button'}, process='notepad.exe')


def test_capability_schema_shapes():
    s = _ua.capability_schema('hotkey')
    assert s['properties']['keys']['maxItems'] == 4
    assert _ua.capability_schema('type')['properties']['text']['type'] == 'string'
    assert _ua.capability_schema('click')['properties']['button']['enum'] == ['left', 'right', 'middle']
    assert 'dry_run' in _ua.capability_schema('click')['properties']
    assert _ua.capability_schema('nope') == {'type': 'object', 'properties': {}}


# ---------------------------------------------------------------------------
# unit: resolve (UIA-first → vision-fallback)
# ---------------------------------------------------------------------------


def test_resolve_coords(tmp_path):
    acts, _, _ = make_actions(tmp_path)
    r = acts.resolve(x=10, y=20)
    assert r['backend'] == 'coords' and r['point'] == [10, 20]


def test_resolve_uia_first(tmp_path):
    acts, _, _ = make_actions(tmp_path)
    r = acts.resolve(target='Сохранить')
    assert r['backend'] == 'uia' and r['point'] == [150, 120]
    assert r['element']['automation_id'] == 'saveBtn' and r['score'] == 1.0
    assert 'el' in r and 'el' not in _ua.public_resolution(r)


def test_resolve_vision_fallback_index(tmp_path):
    acts, _, _ = make_actions(tmp_path, uia_client=None, with_index_doc=True)
    r = acts.resolve(target='Сохранить')
    assert r['backend'] == 'index' and r['point'] == [70, 35]
    assert r['match']['label'] == 'Сохранить'


def test_resolve_vision_fallback_refresh_empty_index(tmp_path):
    empty = tmp_path / 'empty'
    empty.mkdir()
    acts, _, _ = make_actions(empty, uia_client=None, with_index_doc=False)
    assert acts._indexer_obj().latest() is None
    r = acts.resolve(target='Сохранить')
    assert r['backend'] == 'vision' and r['point'] == [70, 35]  # bbox [0.5,0.5,0.9,0.9] * 100x50
    assert acts._indexer_obj().latest() is not None  # индекс обновлён (capture+vision)


def test_resolve_uia_not_found_falls_back_to_index(tmp_path):
    log = []
    root = FakeEl(log, name='Desktop', children=[
        FakeEl(log, name='Другое окно', class_name='Notepad', control_type=50030, pid=1,
               children=[FakeEl(log, name='Не то', automation_id='x', class_name='Button', control_type=50000)],
               rect=FakeRect(0, 0, 100, 100))])
    acts, _, _ = make_actions(tmp_path, uia_client=FakeUiaClient(root), with_index_doc=True)
    r = acts.resolve(target='Сохранить')
    assert r['backend'] == 'index' and r['point'] == [70, 35]


def test_resolve_not_resolved(tmp_path):
    empty = tmp_path / 'empty'
    empty.mkdir()
    acts, _, _ = make_actions(empty, uia_client=None, with_index_doc=False,
                             config={'index_refresh': False})
    r = acts.resolve(target='Нет такого')
    assert r['backend'] is None and r['code'] == 'target_not_resolved'
    assert r['uia_available'] is False


# ---------------------------------------------------------------------------
# unit: execute
# ---------------------------------------------------------------------------


def test_execute_click_uia_invoke(tmp_path):
    acts, inp, log = make_actions(tmp_path)
    r = acts.execute('click', {'target': 'Сохранить'})
    assert r['success'] is True and r['backend'] == 'uia-invoke' and r['point'] == [150, 120]
    assert ('invoke', 'p10000') in log and inp.calls == []  # без координатного ввода
    snap = _obs.snapshot_metrics()
    assert snap['counters'].get('screen.uia.action:action=click,backend=uia-invoke,result=ok') == 1
    assert snap['counters'].get('screen.uia.resolve:backend=uia') == 1


def test_execute_double_click_uia_without_pattern_uses_coords(tmp_path):
    acts, inp, log = make_actions(tmp_path)
    r = acts.execute('double_click', {'target': 'Кнопка без паттерна'})
    assert r['success'] is True and r['backend'] == 'uia-coords' and r['point'] == [350, 120]
    assert inp.calls == [('double_click', 350, 120, 'left')] and log == []


def test_execute_click_vision_fallback_index(tmp_path):
    acts, inp, log = make_actions(tmp_path, uia_client=None)
    r = acts.execute('click', {'target': 'Сохранить'})
    assert r['success'] is True and r['backend'] == 'index' and r['point'] == [70, 35]
    assert inp.calls == [('click', 70, 35, 'left')]


def test_execute_type_uia_value_pattern(tmp_path):
    acts, inp, log = make_actions(tmp_path)
    r = acts.execute('type', {'target': 'Текст документа', 'text': 'привет мир'})
    assert r['success'] is True and r['backend'] == 'uia-value'
    assert ('set_value', 'p10002', 10) in log and not any(c[0] == 'type' for c in inp.calls)
    rows = _screen.journal_read(limit=10, base_dir=str(tmp_path))
    assert rows[-1]['kind'] == 'uia_action' and rows[-1]['text_chars'] == 10
    raw = open(os.path.join(str(tmp_path), 'journal.jsonl'), encoding='utf-8').read()
    assert 'привет мир' not in raw  # SEC-02: текст ввода не в журнале


def test_execute_type_password_field_blocked_then_ack(tmp_path):
    acts, inp, log = make_actions(tmp_path)
    r = acts.execute('type', {'target': 'Пароль', 'text': 's3cret'})
    assert r['success'] is False and r['code'] == 'password_field_blocked'
    assert log == [] and inp.calls == []
    r2 = acts.execute('type', {'target': 'Пароль', 'text': 's3cret', 'allow_password_field': True})
    assert r2['success'] is True and r2['backend'] == 'uia-value'
    assert ('set_value', 'p10002', 6) in log


def test_execute_system_dialog_blocked_then_ack(tmp_path):
    acts, inp, log = make_actions(tmp_path)
    r = acts.execute('click', {'target': 'OK'})
    assert r['success'] is False and r['code'] == 'system_dialog_blocked' and log == []
    r2 = acts.execute('click', {'target': 'OK', 'allow_system_dialog': True})
    assert r2['success'] is True and r2['backend'] == 'uia-invoke'


def test_execute_hotkey_allowlist(tmp_path):
    acts, inp, _ = make_actions(tmp_path)
    r = acts.execute('hotkey', {'keys': ['ctrl', 's']})
    assert r['success'] is True and r['backend'] == 'input'
    assert inp.calls == [('hotkey', ('ctrl', 's'))]
    r_bad = acts.execute('hotkey', {'keys': ['ctrl', 'drop table']})
    assert r_bad['success'] is False and r_bad['code'] == 'invalid_params'


def test_execute_dry_run_no_input(tmp_path):
    acts, inp, log = make_actions(tmp_path)
    r = acts.execute('click', {'target': 'Сохранить', 'dry_run': True})
    assert r['success'] is True and r['dry_run'] is True
    assert r['plan']['backend'] == 'uia' and r['plan']['pattern'] == 'Invoke' and r['plan']['point'] == [150, 120]
    assert inp.calls == [] and log == []
    rows = _screen.journal_read(limit=5, base_dir=str(tmp_path))
    assert rows[-1]['result'] == 'dry_run' and rows[-1]['dry_run'] is True


def test_execute_autonomous_and_abort(tmp_path):
    acts, inp, _ = make_actions(tmp_path)
    r = acts.execute('click', {'x': 1, 'y': 1, 'autonomous': True})
    assert r['success'] is False and r['code'] == 'autonomous_disabled' and inp.calls == []
    acts.abort()
    r2 = acts.execute('click', {'x': 1, 'y': 1})
    assert r2['success'] is False and r2['code'] == 'aborted'
    acts.clear_abort()


def test_execute_target_not_resolved(tmp_path):
    empty = tmp_path / 'empty'
    empty.mkdir()
    acts, inp, _ = make_actions(empty, uia_client=None, with_index_doc=False, config={'index_refresh': False})
    r = acts.execute('click', {'target': 'Нет такого'})
    assert r['success'] is False and r['code'] == 'target_not_resolved'
    assert inp.calls == []


def test_rate_limit_window(tmp_path):
    now = {'t': 1000.0}
    acts, inp, _ = make_actions(tmp_path, config={'max_per_minute': 2}, now=now)
    assert acts.execute('click', {'x': 1, 'y': 1})['success'] is True
    assert acts.execute('click', {'x': 2, 'y': 2})['success'] is True
    r = acts.execute('click', {'x': 3, 'y': 3})
    assert r['success'] is False and r['code'] == 'rate_limited' and r['rate']['recent'] == 2
    now['t'] += 61.0  # окно 60 с истекло
    assert acts.execute('click', {'x': 4, 'y': 4})['success'] is True
    assert inp.calls == [('click', 1, 1, 'left'), ('click', 2, 2, 'left'), ('click', 4, 4, 'left')]


def test_status_shape(tmp_path):
    acts, _, _ = make_actions(tmp_path)
    st = acts.status()
    assert st['autonomous'] is False
    assert {a['id'] for a in st['actions']} == {'screen.uia.click', 'screen.uia.double_click',
                                                'screen.uia.type', 'screen.uia.hotkey',
                                                'screen.uia.select', 'screen.uia.expand', 'screen.uia.scroll'}  # lane55 R-176: +select/expand/scroll
    assert st['backends']['index']['available'] is True
    assert st['rate']['max_per_minute'] == 30 and st['limits']['max_nodes'] == 600


# ---------------------------------------------------------------------------
# gateway (R-018): screen.uia.* = WRITE/confirm
# ---------------------------------------------------------------------------


def test_register_capabilities_on_real_gateway(tmp_path):
    import agent_engine

    acts, inp, log = make_actions(tmp_path)
    gw = agent_engine.CapabilityGateway()
    registered = acts.register_capabilities(gw)
    assert 'screen.uia.click' in registered and 'screen.uia.type' in registered
    assert acts.register_capabilities(gw) == registered  # idempotent
    caps = {c['id']: c for c in gw.list_capabilities()}
    assert caps['screen.uia.click']['level'] == 'write' and caps['screen.uia.click']['policy'] == 'confirm'


def test_gateway_write_confirmation_flow(tmp_path):
    import agent_engine

    acts, inp, log = make_actions(tmp_path)
    gw = agent_engine.CapabilityGateway()
    acts.register_capabilities(gw)

    r = gw.execute('screen.uia.click', {'target': 'Сохранить'})
    assert r['success'] is True and r['status'] == 'confirmation_required' and r['permission'] == 'write'
    assert r['confirmation']['id'] and log == []  # ввод не выполнен до подтверждения

    cid = r['confirmation']['id']
    done = gw.decide(cid, True)
    assert done['status'] == 'done' and done['result']['success'] is True
    assert done['result']['backend'] == 'uia-invoke'
    assert ('invoke', 'p10000') in log

    replay = gw.execute('screen.uia.click', {'target': 'Сохранить'}, confirmation_token=cid)
    assert replay['success'] is False and replay['code'] == 'confirmation_invalid'  # single-use


def test_gateway_autonomous_disabled(tmp_path):
    import agent_engine

    acts, inp, log = make_actions(tmp_path)
    gw = agent_engine.CapabilityGateway()
    acts.register_capabilities(gw)
    r = gw.execute('screen.uia.click', {'x': 1, 'y': 1, 'autonomous': True})
    done = gw.decide(r['confirmation']['id'], True)
    assert done['result']['success'] is False and done['result']['code'] == 'autonomous_disabled'
    assert inp.calls == []


# ---------------------------------------------------------------------------
# e2e REST (slim-app, как tests/test_screen_auto_api.py)
# ---------------------------------------------------------------------------


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu screen-uia2 e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


class FakeEngine:
    def __init__(self, acts):
        import agent_engine
        self.gateway = agent_engine.CapabilityGateway()
        acts.register_capabilities(self.gateway)

    def execute_capability(self, capability_id, params=None, confirmation_token=None):
        return self.gateway.execute(capability_id, params=params, confirmation_token=confirmation_token)


@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    _obs.reset()
    acts, inp, log = make_actions(tmp_path)
    engine = FakeEngine(acts)
    monkeypatch.setattr(_rsa, '_uia', lambda: acts)
    monkeypatch.setattr(_rsa, '_engine', lambda: engine)
    yield acts, inp, log


def test_router_has_uia_endpoints():
    paths = {r.path for r in _rsa.router.routes}
    for p in ('/api/screen-auto/uia/actions', '/api/screen-auto/uia/resolve', '/api/screen-auto/uia/action'):
        assert p in paths, p


def test_uia_actions_status_read_only(client):
    r = client.get('/api/screen-auto/uia/actions')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['autonomous'] is False
    ids = {a['id'] for a in data['actions']}
    assert 'screen.uia.click' in ids and 'screen.uia.hotkey' in ids
    assert data['limits']['max_per_minute'] == 30 and data['rate']['recent'] == 0


def test_uia_mutating_rejected_without_origin(client):
    for path, payload in (('/api/screen-auto/uia/resolve', {'target': 'Сохранить'}),
                          ('/api/screen-auto/uia/action', {'action': 'click', 'params': {'x': 1, 'y': 1}})):
        r = client.post(path, json=payload)
        assert r.status_code == 403 and r.json()['code'] == 'origin_required', path


def test_uia_resolve_dry_run_endpoint(client, _isolate):
    acts, inp, log = _isolate
    r = client.post('/api/screen-auto/uia/resolve', json={'target': 'Сохранить'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['dry_run'] is True
    assert data['resolution']['backend'] == 'uia' and data['resolution']['point'] == [150, 120]
    assert log == [] and inp.calls == []  # dry-run: без ввода
    r_empty = client.post('/api/screen-auto/uia/resolve', json={}, headers=GOOD_ORIGIN)
    assert r_empty.status_code == 400 and r_empty.json()['code'] == 'empty_target'


def test_uia_action_unknown_rejected(client):
    r = client.post('/api/screen-auto/uia/action', json={'action': 'fly'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'invalid_action'
    assert 'screen.uia.click' in r.json()['known']


def test_uia_action_confirmation_flow(client, _isolate):
    acts, inp, log = _isolate
    r = client.post('/api/screen-auto/uia/action',
                    json={'action': 'click', 'params': {'target': 'Сохранить'}}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['status'] == 'confirmation_required' and data['capability'] == 'screen.uia.click'
    assert log == []
    cid = data['confirmation']['id']
    r2 = client.post('/api/screen-auto/uia/action',
                     json={'action': 'click', 'params': {'target': 'Сохранить'}, 'confirmation_token': cid},
                     headers=GOOD_ORIGIN)
    done = r2.json()
    assert done['success'] is True and done['backend'] == 'uia-invoke' and done['point'] == [150, 120]
    assert ('invoke', 'p10000') in log
    r3 = client.post('/api/screen-auto/uia/action',
                     json={'action': 'click', 'params': {'target': 'Сохранить'}, 'confirmation_token': cid},
                     headers=GOOD_ORIGIN)
    assert r3.json()['code'] == 'confirmation_invalid'


def test_uia_action_dry_run_via_gateway(client, _isolate):
    acts, inp, log = _isolate
    r = client.post('/api/screen-auto/uia/action',
                    json={'action': 'type', 'params': {'target': 'Текст документа', 'text': 'abc', 'dry_run': True}},
                    headers=GOOD_ORIGIN)
    cid = r.json()['confirmation']['id']
    r2 = client.post('/api/screen-auto/uia/action',
                     json={'action': 'type', 'params': {'target': 'Текст документа', 'text': 'abc', 'dry_run': True},
                           'confirmation_token': cid},
                     headers=GOOD_ORIGIN)
    done = r2.json()
    assert done['success'] is True and done['dry_run'] is True and done['plan']['text_chars'] == 3
    assert log == [] and inp.calls == []
