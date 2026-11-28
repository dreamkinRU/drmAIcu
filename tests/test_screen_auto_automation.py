# -*- coding: utf-8 -*-
"""Lane4 SCREEN-AUTO (issue #107, R-048/SCREEN-03): unit-тесты core/screen/automation.py.

Моки input/UIA/capture/vision (без реальных pyautogui/comtypes/экрана). Проверяем: валидацию params,
bounds-check координат, autonomous=off, abort fail-safe, UIA-first → vision-fallback резолв target,
CRITICAL → gate pre-check (blocked не исполняется), batch fail-fast + abort между шагами,
регистрацию capabilities screen.* в настоящий CapabilityGateway (R-018): WRITE → confirmation_required →
token → done; CRITICAL screen.delete → confirmation token; duplicate-регистрация idempotent.
"""
import json
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core import obs as _obs  # noqa: E402
from core.screen import automation as _auto  # noqa: E402
from core.screen import gate as _gate  # noqa: E402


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

    def drag(self, x, y, to_x, to_y):
        self.calls.append(('drag', x, y, to_x, to_y))

    def scroll(self, amount, x=None, y=None):
        self.calls.append(('scroll', amount, x, y))

    def typewrite(self, text, interval=0.01):
        self.calls.append(('type', len(text), interval))

    def hotkey(self, keys):
        self.calls.append(('hotkey', tuple(keys)))

    def press(self, key):
        self.calls.append(('press', key))

    def set_clipboard(self, text):
        self.calls.append(('clip_set', len(text)))

    def get_clipboard(self):
        return 'clipboard-secret-value'


class FakeUIA:
    def __init__(self, found=None):
        self.found = found
        self.queries = []

    def find(self, target):
        self.queries.append(target)
        return self.found


def fake_capture(monitor=0):
    return {'png': b'\x89PNG-fake', 'width': 1920, 'height': 1080, 'at': '2026-11-28T00:00:00Z'}


def vision_match(image_png, prompt, model=None):
    return {
        'text': '{"target_found": true, "wrong_element": false}',
        'elements': [{'name': 'Сохранить', 'bbox': [100, 100, 200, 140], 'confidence': 0.95}],
        'model': 'qwen2-vl-fake', 'vram_mb': 1234,
    }


def vision_none(image_png, prompt, model=None):
    return {'text': '{"target_found": false}', 'elements': [], 'model': 'qwen2-vl-fake', 'vram_mb': 1000}


def make_auto(tmp_path, vision_fn=vision_match, uia_found='unset', input_backend=None):
    inp = input_backend or FakeInput()
    uia = None if uia_found == 'unset' else FakeUIA(found=uia_found)
    g = _gate.VisualGate(capture_fn=fake_capture, vision_fn=vision_fn)
    auto = _auto.OSAutomation(
        input_backend=inp, uia=uia, capture_fn=fake_capture, vision_fn=vision_fn,
        gate=g, journal_path=str(tmp_path / 'automation.jsonl'), min_interval_sec=0,
    )
    return auto, inp, g


@pytest.fixture(autouse=True)
def _clean_obs():
    _obs.reset()
    yield


# --- validation -------------------------------------------------------------


def test_validate_unknown_action():
    assert _auto.validate_action_params('fly', {}) != []


def test_validate_click_requires_point_or_target():
    assert any('x/y or target' in e for e in _auto.validate_action_params('click', {}))
    assert _auto.validate_action_params('click', {'x': 1, 'y': 2}) == []
    assert _auto.validate_action_params('click', {'target': 'OK'}) == []


def test_validate_bounds():
    errs = _auto.validate_action_params('click', {'x': 5000, 'y': 10}, width=1920, height=1080)
    assert any('out of screen bounds' in e for e in errs)
    assert _auto.validate_action_params('click', {'x': 100, 'y': 100}, width=1920, height=1080) == []


def test_validate_text_limits_and_keys():
    assert any('text required' in e for e in _auto.validate_action_params('type', {}))
    assert any('too long' in e for e in _auto.validate_action_params('type', {'text': 'x' * 2001}))
    assert any('too long' in e for e in _auto.validate_action_params('clipboard_set', {'text': 'x' * 10001}))
    assert _auto.validate_action_params('type', {'text': 'привет'}) == []
    assert any('allowlist' in e for e in _auto.validate_action_params('hotkey', {'keys': ['ctrl', 'rm -rf']}))
    assert _auto.validate_action_params('hotkey', {'keys': ['ctrl', 's']}) == []
    assert any('allowlist' in e for e in _auto.validate_action_params('press', {'key': 'win'})) is False
    assert any('allowlist' in e for e in _auto.validate_action_params('press', {'key': 'evil;key'}))


def test_validate_batch_rules():
    assert any('steps required' in e for e in _auto.validate_action_params('batch', {'steps': []}))
    assert any('1..50' in e for e in _auto.validate_action_params('batch', {'steps': [{}] * 51}))
    nested = _auto.validate_action_params('batch', {'steps': [{'action': 'batch', 'params': {'steps': []}}]})
    assert any('nested batch' in e for e in nested)
    bad_step = _auto.validate_action_params('batch', {'steps': [{'action': 'click', 'params': {}}]})
    assert any('steps[0]' in e for e in bad_step)
    ok = _auto.validate_action_params('batch', {'steps': [{'action': 'click', 'params': {'x': 1, 'y': 2}}]})
    assert ok == []


def test_autonomous_in_params_rejected_by_validation():
    errs = _auto.validate_action_params('click', {'x': 1, 'y': 1, 'autonomous': True})
    assert any('autonomous' in e for e in errs)


# --- execution ---------------------------------------------------------------


def test_execute_click_by_coords(tmp_path):
    auto, inp, _ = make_auto(tmp_path)
    r = auto.execute('click', {'x': 10, 'y': 20})
    assert r['success'] is True and r['backend'] == 'coords' and r['point'] == [10, 20]
    assert inp.calls == [('click', 10, 20, 'left')]
    snap = _obs.snapshot_metrics()
    assert snap['counters'].get('screen.action:action=click,result=ok') == 1
    rows = auto.journal_read()
    assert len(rows) == 1 and rows[0]['action'] == 'click' and rows[0]['result'] == 'ok'
    assert rows[0]['point'] == [10, 20]


def test_execute_autonomous_rejected(tmp_path):
    auto, inp, _ = make_auto(tmp_path)
    r = auto.execute('click', {'x': 1, 'y': 1, 'autonomous': True})
    assert r['success'] is False and r['code'] == 'autonomous_disabled'
    assert inp.calls == []


def test_execute_abort_fail_safe(tmp_path):
    auto, inp, _ = make_auto(tmp_path)
    auto.abort()
    r = auto.execute('click', {'x': 1, 'y': 1})
    assert r['success'] is False and r['code'] == 'aborted'
    assert inp.calls == []
    auto.clear_abort()
    assert auto.abort_set() is False


def test_execute_invalid_params(tmp_path):
    auto, inp, _ = make_auto(tmp_path)
    r = auto.execute('click', {})
    assert r['success'] is False and r['code'] == 'invalid_params'
    r = auto.execute('click', {'x': 99999, 'y': 1})
    assert r['success'] is False and r['code'] == 'invalid_params'
    assert inp.calls == []


def test_target_resolved_uia_first(tmp_path):
    auto, inp, _ = make_auto(tmp_path, uia_found={'x': 5, 'y': 6, 'name': 'Сохранить'})
    r = auto.execute('click', {'target': 'Сохранить'})
    assert r['success'] is True
    assert r['backend'] == 'uia' and r['point'] == [5, 6]
    assert inp.calls == [('click', 5, 6, 'left')]
    assert r['gate'] is not None and r['gate']['allowed'] is True


def test_target_resolved_vision_fallback(tmp_path):
    auto, inp, _ = make_auto(tmp_path, uia_found=None)
    r = auto.execute('click', {'target': 'Сохранить'})
    assert r['success'] is True
    assert r['backend'] in ('vision-gate', 'vision')
    assert r['point'] == [150, 120]
    assert inp.calls and inp.calls[0][0] == 'click'


def test_target_not_resolved(tmp_path):
    auto, inp, _ = make_auto(tmp_path, vision_fn=vision_none, uia_found=None)
    r = auto.execute('click', {'target': 'Нет такого'})
    assert r['success'] is False and r['code'] == 'gate_blocked'
    assert r['reason'] == 'target_not_found'
    assert inp.calls == []


def test_critical_delete_blocked_by_gate(tmp_path):
    auto, inp, _ = make_auto(tmp_path, vision_fn=vision_none)
    r = auto.execute('delete', {'target': 'Корзина'})
    assert r['success'] is False and r['code'] == 'gate_blocked'
    assert inp.calls == []
    snap = _obs.snapshot_metrics()
    assert snap['counters'].get('screen.action:action=delete,result=blocked') == 1


def test_critical_delete_allowed_after_gate(tmp_path):
    auto, inp, _ = make_auto(tmp_path, vision_fn=vision_match)
    r = auto.execute('delete', {'target': 'Сохранить'})
    assert r['success'] is True and r['gate']['allowed'] is True
    assert inp.calls == [('press', 'delete')]


def test_clipboard_get_not_journaled_content(tmp_path):
    auto, inp, _ = make_auto(tmp_path)
    r = auto.execute('clipboard_get', {})
    assert r['success'] is True and r['clipboard_chars'] == len('clipboard-secret-value')
    raw = open(str(tmp_path / 'automation.jsonl'), encoding='utf-8').read()
    assert 'clipboard-secret-value' not in raw


def test_type_and_hotkey(tmp_path):
    auto, inp, _ = make_auto(tmp_path)
    assert auto.execute('type', {'text': 'hello'})['success'] is True
    assert auto.execute('hotkey', {'keys': ['ctrl', 's']})['success'] is True
    assert ('type', 5, 0.01) in inp.calls and ('hotkey', ('ctrl', 's')) in inp.calls


# --- batch -------------------------------------------------------------------


def test_batch_ok(tmp_path):
    auto, inp, _ = make_auto(tmp_path)
    r = auto.execute_batch([
        {'action': 'click', 'params': {'x': 1, 'y': 2}},
        {'action': 'type', 'params': {'text': 'ok'}},
    ])
    assert r['success'] is True and r['completed'] == 2 and r['total'] == 2
    assert [s['index'] for s in r['steps']] == [0, 1]


def test_batch_fail_fast(tmp_path):
    auto, inp, _ = make_auto(tmp_path)
    r = auto.execute_batch([
        {'action': 'click', 'params': {'x': 1, 'y': 2}},
        {'action': 'nope', 'params': {}},
        {'action': 'click', 'params': {'x': 3, 'y': 4}},
    ])
    assert r['success'] is False and r['completed'] == 1 and len(r['steps']) == 2
    assert r['steps'][1]['success'] is False


def test_batch_abort_between_steps(tmp_path):
    class AbortingInput(FakeInput):
        def click(self, x, y, button='left'):
            super().click(x, y, button)
            auto.abort()

    auto, inp, _ = make_auto(tmp_path, input_backend=AbortingInput())
    r = auto.execute_batch([
        {'action': 'click', 'params': {'x': 1, 'y': 2}},
        {'action': 'click', 'params': {'x': 3, 'y': 4}},
    ])
    assert r['success'] is False and len(r['steps']) == 2
    assert r['steps'][1]['code'] == 'aborted'


def test_batch_limits(tmp_path):
    auto, _, _ = make_auto(tmp_path)
    r = auto.execute_batch([])
    assert r['success'] is False and r['code'] == 'invalid_params'
    r = auto.execute_batch([{'action': 'click', 'params': {'x': 1, 'y': 1}}] * 51)
    assert r['success'] is False and r['code'] == 'invalid_params'


# --- gateway (R-018) ----------------------------------------------------------


def test_register_capabilities_on_real_gateway(tmp_path):
    import agent_engine

    auto, inp, _ = make_auto(tmp_path)
    gw = agent_engine.CapabilityGateway()
    registered = auto.register_capabilities(gw)
    assert 'screen.click' in registered and 'screen.delete' in registered and 'screen.batch' in registered
    assert auto.register_capabilities(gw) == registered  # idempotent
    caps = {c['id']: c for c in gw.list_capabilities()}
    assert caps['screen.click']['level'] == 'write' and caps['screen.click']['policy'] == 'confirm'
    assert caps['screen.delete']['level'] == 'critical' and caps['screen.delete']['policy'] == 'critical'


def test_gateway_write_requires_confirmation_then_token(tmp_path):
    import agent_engine

    auto, inp, _ = make_auto(tmp_path)
    gw = agent_engine.CapabilityGateway()
    auto.register_capabilities(gw)

    r = gw.execute('screen.click', {'x': 7, 'y': 8})
    assert r['success'] is True and r['status'] == 'confirmation_required'
    assert r['permission'] == 'write' and r['confirmation']['id']
    assert inp.calls == []

    cid = r['confirmation']['id']
    rej = gw.decide(cid, False)
    assert rej['status'] == 'rejected'

    r2 = gw.execute('screen.click', {'x': 7, 'y': 8})
    cid2 = r2['confirmation']['id']
    done = gw.decide(cid2, True)
    assert done['status'] == 'done' and done['result']['success'] is True
    assert done['result']['point'] == [7, 8]
    assert inp.calls == [('click', 7, 8, 'left')]

    replay = gw.execute('screen.click', {'x': 7, 'y': 8}, confirmation_token=cid2)
    assert replay['success'] is False and replay['code'] == 'confirmation_invalid'  # single-use


def test_gateway_critical_delete_token(tmp_path):
    import agent_engine

    auto, inp, _ = make_auto(tmp_path)
    gw = agent_engine.CapabilityGateway()
    auto.register_capabilities(gw)
    r = gw.execute('screen.delete', {'target': 'Сохранить'})
    assert r['status'] == 'confirmation_required' and r['permission'] == 'critical'
    done = gw.decide(r['confirmation']['id'], True)
    assert done['status'] == 'done' and done['result']['success'] is True
    assert inp.calls == [('press', 'delete')]


def test_gateway_batch_via_confirmation(tmp_path):
    import agent_engine

    auto, inp, _ = make_auto(tmp_path)
    gw = agent_engine.CapabilityGateway()
    auto.register_capabilities(gw)
    r = gw.execute('screen.batch', {'steps': [{'action': 'click', 'params': {'x': 1, 'y': 1}}]})
    assert r['status'] == 'confirmation_required'
    done = gw.decide(r['confirmation']['id'], True)
    assert done['result']['success'] is True and done['result']['completed'] == 1


def test_gateway_schema_rejects_bad_batch(tmp_path):
    import agent_engine

    auto, _, _ = make_auto(tmp_path)
    gw = agent_engine.CapabilityGateway()
    auto.register_capabilities(gw)
    r = gw.execute('screen.batch', {'steps': []})
    assert r['success'] is False and r['code'] == 'invalid_params'


def test_gateway_autonomous_disabled(tmp_path):
    import agent_engine

    auto, inp, _ = make_auto(tmp_path)
    gw = agent_engine.CapabilityGateway()
    auto.register_capabilities(gw)
    r = gw.execute('screen.click', {'x': 1, 'y': 1})
    done = gw.decide(r['confirmation']['id'], True)
    r2 = gw.execute('screen.click', {'x': 1, 'y': 1, 'autonomous': True})
    done2 = gw.decide(r2['confirmation']['id'], True)
    assert done2['result']['success'] is False and done2['result']['code'] == 'autonomous_disabled'
    assert ('click', 1, 1, 'left') in inp.calls


def test_journal_redaction(tmp_path):
    auto, _, _ = make_auto(tmp_path)
    auto.journal_append({'action': 'type', 'note': 'password=hunter2 token=abc123'})
    rows = auto.journal_read()
    assert rows and 'hunter2' not in json.dumps(rows, ensure_ascii=False)


def test_backend_info_keys():
    auto = _auto.OSAutomation(input_backend=FakeInput(), journal_path=None)
    info = auto.backend_info()
    assert set(info) == {'pyautogui', 'pyperclip', 'uia_comtypes', 'win32api', 'xdotool', 'capture', 'vision'}
    assert all(isinstance(v, dict) and 'available' in v for v in info.values())


def test_capability_schema_shapes():
    s_click = _auto.capability_schema('click')
    assert s_click['properties']['button']['enum'] == ['left', 'right', 'middle']
    s_batch = _auto.capability_schema('batch')
    assert s_batch['properties']['steps']['maxItems'] == _auto.MAX_BATCH_STEPS
    s_type = _auto.capability_schema('type')
    assert s_type['properties']['text']['type'] == 'string'
