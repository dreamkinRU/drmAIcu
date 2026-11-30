# -*- coding: utf-8 -*-
"""lane55 SCREEN-STAB (issue #204, R-176): computer_use_success_rate — UIA-first, локальный VLM-tier.

Тесты (все UIA/input/index — фейки, без реального экрана/Windows):
- новые action types uia_actions: select / expand / scroll / hotkey combos (валидация, schema, UIA patterns, fallback);
- resolve vision-index -> UIA с bbox-refinement (uia_audit.pick_best_candidate: дубли имён + bbox_abs);
- guardrails в пайплайн execute (fail-closed при наличии policy: unknown/blacklist -> block + violation);
- fail-closed: UIA недоступен -> vision-fallback (лог, без падения);
- bench computer-use (core/screen/bench.py, 8 fake-сценариев): success_rate >= 0.80, uia_first_share,
  guardrails violations = 0, метрики OBS (screen.computer_use.success_rate / screen.uia_first_share),
  journal + envelope-отчёт data/screen/computer_use_bench.json;
- domain status: VLM-tier local-first (cloud — opt-in), цели/пороги bench в /api/screen/domain/status.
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
import core.screen as _screen  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
from core.screen import bench as _bench  # noqa: E402
from core.screen import domain as _domain  # noqa: E402
from core.screen import guardrails as _gr  # noqa: E402
from core.screen import index as _index  # noqa: E402
from core.screen import uia_actions as _ua  # noqa: E402
from core.screen import uia_audit as _uia_audit  # noqa: E402

W, H = 100, 50
PNG = b'\x89PNG-fake'

RES_LOW = {'ram': {'supported': True, 'used_gb': 4.0, 'total_gb': 16.0},
           'vram': {'supported': True, 'used_gb': 1.0, 'total_gb': 16.0, 'gpus': 1}}

CONTOUR = {
    'summary': 'Окно Блокнота',
    'active_window': 'Блокнот',
    'elements': [
        {'label': 'Сохранить', 'role': 'button', 'bbox': [1.0, 2.0, 4.0, 2.8], 'text': 'Сохранить', 'state': 'active'},
        {'label': 'Vision-only кнопка', 'role': 'button', 'bbox': [0.5, 0.5, 0.9, 0.9], 'text': 'Vision-only кнопка', 'state': 'active'},
    ],
    'notable_states': [],
}


def fake_capture(monitor=0):
    return {'png': PNG, 'width': W, 'height': H, 'at': '2026-12-01T12:00:00.000Z',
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

    def scroll(self, amount, x=None, y=None):
        self.calls.append(('scroll', amount, x, y))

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

    def Select(self):
        self._log.append(('select', self._kind))

    def Toggle(self):
        self._log.append(('toggle', self._kind))

    def Expand(self):
        self._log.append(('expand', self._kind))

    def Collapse(self):
        self._log.append(('collapse', self._kind))

    def Scroll(self, h, v):
        self._log.append(('scroll', self._kind, h, v))

    def SetScrollPercent(self, h, v):
        self._log.append(('set_scroll_percent', self._kind, h, v))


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
    """Fake UIA-дерево: save(Invoke), file item(без pattern), edit(Value), list item(SelectionItem),
    tree node(ExpandCollapse), scroll pane(Scroll). Vision-only кнопка — только в индексе."""
    save = FakeEl(log, name='Сохранить', automation_id='saveBtn', class_name='Button', control_type=50000,
                  pid=4321, rect=FakeRect(100, 100, 200, 140), patterns=(10000,))
    file_item = FakeEl(log, name='отчёт.txt', automation_id='fileItem', class_name='ListItem', control_type=50007,
                       pid=4321, rect=FakeRect(10, 300, 200, 330), patterns=())
    edit = FakeEl(log, name='Текст документа', automation_id='docEdit', class_name='Edit', control_type=50004,
                  pid=4321, rect=FakeRect(0, 200, 800, 600), patterns=(10002,))
    list_item = FakeEl(log, name='Пункт списка', automation_id='listItem', class_name='ListItem', control_type=50007,
                       pid=4321, rect=FakeRect(300, 300, 420, 330), patterns=(10010,))
    tree_node = FakeEl(log, name='Дерево узлов', automation_id='treeNode', class_name='TreeItem', control_type=50024,
                       pid=4321, rect=FakeRect(300, 400, 420, 430), patterns=(10005,))
    pane = FakeEl(log, name='Область прокрутки', automation_id='scrollPane', class_name='Pane', control_type=50031,
                  pid=4321, rect=FakeRect(500, 200, 700, 500), patterns=(10004,))
    notepad = FakeEl(log, name='Блокнот — заметки.txt', class_name='Notepad', control_type=50030, pid=4321,
                     children=[save, file_item, edit, list_item, tree_node, pane], rect=FakeRect(0, 0, 800, 600))
    root = FakeEl(log, name='Desktop', class_name='Progman', control_type=50033,
                  children=[notepad], rect=FakeRect(0, 0, 1920, 1080))
    return FakeUiaClient(root)


def make_indexer(tmp_path, with_doc=True):
    idx = _index.ScreenIndexer(base_dir=str(tmp_path), resources_fn=lambda: RES_LOW)
    if with_doc:
        doc = {
            'schema_version': 1, 'kind': 'screen-index', 'at': '2026-12-01T12:00:00.000Z', 'monitor': 0,
            'shot': {'width': W, 'height': H, 'at': '2026-12-01T12:00:00.000Z', 'backend': 'fake'},
            'model': 'qwen2-vl-fake', 'tier': 'small', 'vram_mb': 1000, 'vram_usage': 0.1,
            'router': {}, 'elapsed_ms': 10.0, 'summary': 'Окно Блокнота', 'active_window': 'Блокнот',
            'notable_states': [],
            'elements': [
                {'label': 'Сохранить', 'role': 'button', 'bbox': [1.0, 2.0, 4.0, 2.8],
                 'bbox_abs': [100, 100, 400, 140], 'text': 'Сохранить', 'state': 'active'},
                {'label': 'Vision-only кнопка', 'role': 'button', 'bbox': [0.5, 0.5, 0.9, 0.9],
                 'bbox_abs': [50, 25, 90, 45], 'text': 'Vision-only кнопка', 'state': 'active'},
                {'label': 'отчёт.txt', 'role': 'other', 'bbox': None,
                 'bbox_abs': [10, 300, 200, 330], 'text': 'отчёт.txt', 'state': ''},
                {'label': 'Текст документа', 'role': 'input', 'bbox': None,
                 'bbox_abs': [0, 200, 800, 600], 'text': '', 'state': ''},
                {'label': 'Пункт списка', 'role': 'other', 'bbox': None,
                 'bbox_abs': [300, 300, 420, 330], 'text': 'Пункт списка', 'state': ''},
                {'label': 'Дерево узлов', 'role': 'other', 'bbox': None,
                 'bbox_abs': [300, 400, 420, 430], 'text': 'Дерево узлов', 'state': ''},
                {'label': 'Область прокрутки', 'role': 'other', 'bbox': None,
                 'bbox_abs': [500, 200, 700, 500], 'text': '', 'state': ''},
            ],
            'prompt_chars': 100,
        }
        entries = os.path.join(str(tmp_path), 'index', 'entries')
        os.makedirs(entries, exist_ok=True)
        _screen._atomic_write_json(os.path.join(str(tmp_path), 'index', 'latest.json'), doc)
    return idx


def make_actions(tmp_path, uia_client='default', with_index_doc=True, config=None):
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
        config=dict({'min_interval_sec': 0, 'max_per_minute': 60, 'index_refresh': True}, **(config or {})),
    )
    return acts, inp, log


@pytest.fixture(autouse=True)
def _clean_obs():
    _obs.reset()
    yield


# ---------------------------------------------------------------------------
# unit: новые action types — валидация / schema
# ---------------------------------------------------------------------------


def test_validate_new_actions():
    assert _ua.validate_uia_params('select', {}) != []          # target/x/y required
    assert _ua.validate_uia_params('select', {'target': 'Пункт списка'}) == []
    assert _ua.validate_uia_params('expand', {'target': 'Узел'}) == []
    assert any('collapse must be bool' in e for e in _ua.validate_uia_params('expand', {'target': 'Узел', 'collapse': 'yes'}))
    assert any('amount required' in e for e in _ua.validate_uia_params('scroll', {}))
    assert any('out of range' in e for e in _ua.validate_uia_params('scroll', {'amount': 500}))
    assert _ua.validate_uia_params('scroll', {'amount': -100}) == []   # без target/x/y — ок (point_optional)
    assert _ua.validate_uia_params('scroll', {'amount': 3, 'x': 1, 'y': 2}) == []
    assert _ua.validate_uia_params('hotkey', {'keys': ['ctrl', 'shift', 's']}) == []  # combo 3 ключа
    assert any('allowlist' in e for e in _ua.validate_uia_params('hotkey', {'keys': ['ctrl', 'rm -rf']}))


def test_capability_schema_new_actions():
    s_scroll = _ua.capability_schema('scroll')
    assert s_scroll['properties']['amount'] == {'type': 'number', 'minimum': -100, 'maximum': 100}
    assert 'collapse' in _ua.capability_schema('expand')['properties']
    assert 'keys' in _ua.capability_schema('hotkey')['properties']
    assert 'target' in _ua.capability_schema('select')['properties']


def test_status_lists_new_actions(tmp_path):
    acts, _, _ = make_actions(tmp_path)
    st = acts.status()
    ids = {a['id'] for a in st['actions']}
    assert {'screen.uia.select', 'screen.uia.expand', 'screen.uia.scroll'} <= ids
    assert st['limits']['max_scroll_amount'] == 100
    assert 'uia_first_share' in st


# ---------------------------------------------------------------------------
# unit: execute новых action types (UIA patterns + fallback)
# ---------------------------------------------------------------------------


def test_execute_select_via_selection_item(tmp_path):
    acts, inp, log = make_actions(tmp_path)
    r = acts.execute('select', {'target': 'Пункт списка'})
    assert r['success'] is True and r['backend'] == 'uia-select' and r['point'] == [360, 315]
    assert ('select', 'p10010') in log and inp.calls == []


def test_execute_select_toggle_fallback(tmp_path):
    log = []
    toggle_el = FakeEl(log, name='Опция', automation_id='optToggle', class_name='CheckBox', control_type=50002,
                       pid=4321, rect=FakeRect(10, 10, 60, 40), patterns=(10015,))
    root = FakeEl(log, name='Desktop', children=[FakeEl(log, name='App', class_name='Window', control_type=50030,
                                                         children=[toggle_el], rect=FakeRect(0, 0, 100, 100))],
                  rect=FakeRect(0, 0, 1920, 1080))
    acts, inp, _ = make_actions(tmp_path, uia_client=FakeUiaClient(root), with_index_doc=False,
                               config={'index_refresh': False})
    r = acts.execute('select', {'target': 'Опция'})
    assert r['success'] is True and r['backend'] == 'uia-toggle'
    assert ('toggle', 'p10015') in log


def test_execute_expand_and_collapse(tmp_path):
    acts, inp, log = make_actions(tmp_path)
    r = acts.execute('expand', {'target': 'Дерево узлов'})
    assert r['success'] is True and r['backend'] == 'uia-expand'
    assert ('expand', 'p10005') in log
    r2 = acts.execute('expand', {'target': 'Дерево узлов', 'collapse': True})
    assert r2['success'] is True and ('collapse', 'p10005') in log
    assert inp.calls == []


def test_execute_scroll_uia_pattern(tmp_path):
    acts, inp, log = make_actions(tmp_path)
    r = acts.execute('scroll', {'target': 'Область прокрутки', 'amount': 5})
    assert r['success'] is True and r['backend'] == 'uia-scroll'
    assert ('scroll', 'p10004', 0, _ua.UIA_SCROLL_LARGE_INCREMENT) in log
    assert inp.calls == []
    r_up = acts.execute('scroll', {'target': 'Область прокрутки', 'amount': -3})
    assert r_up['success'] is True and ('scroll', 'p10004', 0, _ua.UIA_SCROLL_LARGE_DECREMENT) in log


def test_execute_scroll_without_target_uses_input(tmp_path):
    acts, inp, log = make_actions(tmp_path)
    r = acts.execute('scroll', {'amount': 4})
    assert r['success'] is True and r['backend'] == 'input'
    assert inp.calls == [('scroll', 4, None, None)] and log == []


def test_execute_scroll_vision_fallback(tmp_path):
    acts, inp, log = make_actions(tmp_path, uia_client=None)
    r = acts.execute('scroll', {'target': 'Vision-only кнопка', 'amount': 2})
    assert r['success'] is True and r['backend'] == 'index'
    assert inp.calls == [('scroll', 2, 70, 35)]


def test_execute_hotkey_combo(tmp_path):
    acts, inp, _ = make_actions(tmp_path)
    r = acts.execute('hotkey', {'keys': ['ctrl', 'shift', 's']})
    assert r['success'] is True and inp.calls == [('hotkey', ('ctrl', 'shift', 's'))]


def test_execute_new_actions_dry_run(tmp_path):
    acts, inp, log = make_actions(tmp_path)
    r = acts.execute('select', {'target': 'Пункт списка', 'dry_run': True})
    assert r['success'] is True and r['dry_run'] is True
    assert r['plan']['backend'] == 'uia' and r['plan']['patterns'] == ['SelectionItem', 'Toggle', 'Invoke']
    assert inp.calls == [] and log == []
    r2 = acts.execute('scroll', {'amount': 3, 'dry_run': True})
    assert r2['success'] is True and r2['plan']['amount'] == 3
    r3 = acts.execute('expand', {'target': 'Дерево узлов', 'collapse': True, 'dry_run': True})
    assert r3['success'] is True and r3['plan']['collapse'] is True


# ---------------------------------------------------------------------------
# unit: resolve vision-index -> UIA с bbox-refinement (uia_audit)
# ---------------------------------------------------------------------------


def test_bbox_iou_and_refine():
    assert _uia_audit.bbox_iou([0, 0, 10, 10], [0, 0, 10, 10]) == 1.0
    assert _uia_audit.bbox_iou([0, 0, 10, 10], [20, 20, 30, 30]) == 0.0
    assert _uia_audit.bbox_iou({'left': 0, 'top': 0, 'right': 10, 'bottom': 10}, [5, 5, 15, 15]) == round(25 / 175, 4)
    assert _uia_audit.bbox_iou(None, [0, 0, 1, 1]) is None
    assert _uia_audit.refine_score(0.8, {'left': 0, 'top': 0, 'right': 10, 'bottom': 10}, [0, 0, 10, 10]) == 1.1
    assert _uia_audit.refine_score(0.8, None, None) == 0.8


def test_pick_best_candidate_prefers_overlapping_rect():
    cands = [
        {'el': 'A', 'info': {'name': 'Save', 'rect': {'left': 1500, 'top': 800, 'right': 1600, 'bottom': 840}}, 'score': 1.0},
        {'el': 'B', 'info': {'name': 'Save', 'rect': {'left': 50, 'top': 25, 'right': 90, 'bottom': 45}}, 'score': 1.0},
    ]
    best = _uia_audit.pick_best_candidate(cands, bbox_abs=[50, 25, 90, 45], min_score=0.5)
    assert best is not None and best['el'] == 'B' and best['refined'] is True and best['score'] == 1.3
    assert _uia_audit.pick_best_candidate(cands, bbox_abs=None, min_score=0.5)['el'] == 'A'  # первый при равном score
    assert _uia_audit.pick_best_candidate([], bbox_abs=None) is None
    assert _uia_audit.pick_best_candidate([{'el': 'A', 'info': {}, 'score': 0.1}], min_score=0.5) is None


def test_resolve_bbox_refinement_selects_near(tmp_path):
    """Дубликаты имени + bbox_abs из индекса: resolve выбирает элемент с перекрытием rect."""
    log = []
    near = FakeEl(log, name='Сохранить', automation_id='saveNear', class_name='Button', control_type=50000,
                  pid=4321, rect=FakeRect(100, 100, 200, 140), patterns=(10000,))
    far = FakeEl(log, name='Сохранить', automation_id='saveFar', class_name='Button', control_type=50000,
                 pid=4321, rect=FakeRect(1500, 800, 1600, 840), patterns=(10000,))
    root = FakeEl(log, name='Desktop', children=[FakeEl(log, name='App', class_name='Window', control_type=50030,
                                                         children=[far, near], rect=FakeRect(0, 0, 1920, 1080))],
                  rect=FakeRect(0, 0, 1920, 1080))
    acts, _, _ = make_actions(tmp_path, uia_client=FakeUiaClient(root))
    # index match 'Сохранить' имеет bbox_abs [100,100,400,140] -> IoU с near rect [100,100,200,140] > 0
    r = acts.resolve(target='Сохранить')
    assert r['backend'] == 'uia' and r['element']['automation_id'] == 'saveNear' and r['point'] == [150, 120]
    assert r['score'] > 1.0  # 1.0 + 0.3*IoU(bbox_abs, near rect)


# ---------------------------------------------------------------------------
# fail-closed: UIA недоступен -> vision-fallback (лог, без падения)
# ---------------------------------------------------------------------------


def test_uia_unavailable_falls_back_to_index_no_crash(tmp_path):
    acts, inp, log = make_actions(tmp_path, uia_client=None)
    r = acts.resolve(target='Сохранить')
    assert r['backend'] == 'index' and r['point'] == [250, 120]
    r2 = acts.execute('click', {'target': 'Сохранить'})
    assert r2['success'] is True and r2['backend'] == 'index'
    assert inp.calls == [('click', 250, 120, 'left')]
    snap = _obs.snapshot_metrics()
    assert snap['counters'].get('screen.uia.resolve:backend=index') == 1
    assert snap['counters'].get('screen.uia.resolve:backend=uia', 0) == 0


def test_uia_unavailable_empty_index_refreshes_vision(tmp_path):
    empty = tmp_path / 'empty'
    empty.mkdir()
    acts, inp, _ = make_actions(empty, uia_client=None, with_index_doc=False)
    r = acts.resolve(target='Vision-only кнопка')
    assert r['backend'] == 'vision' and r['point'] == [70, 35]  # refresh через fake capture+vision
    assert acts._indexer_obj().latest() is not None
    r2 = acts.execute('click', {'target': 'Vision-only кнопка'})
    assert r2['success'] is True and r2['backend'] in ('vision', 'index')  # индекс уже обновлён


# ---------------------------------------------------------------------------
# guardrails в пайплайн execute (fail-closed при наличии policy-файла)
# ---------------------------------------------------------------------------


def test_guardrails_block_blacklisted_app(tmp_path, monkeypatch):
    acts, inp, log = make_actions(tmp_path)
    _gr.save_policy({'unknown': 'allow', 'apps': {'blacklist': ['evil.exe']}}, base_dir=str(tmp_path))
    monkeypatch.setattr(_ua, '_process_name', lambda pid: 'evil.exe')
    r = acts.execute('click', {'target': 'Сохранить'})
    assert r['success'] is False and r['code'] == 'guardrails_blocked'
    assert 'app_blacklisted' in r['reasons']
    assert inp.calls == [] and log == []
    snap = _obs.snapshot_metrics()
    assert any(k.startswith('screen.guardrails.violation:') and 'reason=app_blacklisted' in k for k in snap['counters'])
    events = _obs.query(limit=20, search='guardrails')
    assert any('BLOCKED' in str(e.get('message') or '') for e in events)


def test_guardrails_fail_closed_unknown_app(tmp_path, monkeypatch):
    acts, inp, log = make_actions(tmp_path)
    _gr.save_policy({}, base_dir=str(tmp_path))  # дефолты: unknown='block'
    monkeypatch.setattr(_ua, '_process_name', lambda pid: 'unknown-app.exe')
    r = acts.execute('click', {'target': 'Сохранить'})
    assert r['success'] is False and r['code'] == 'guardrails_blocked'
    assert 'app_unknown' in r['reasons']
    assert inp.calls == [] and log == []


def test_guardrails_sensitive_element_blocked(tmp_path, monkeypatch):
    log = []
    pwd = FakeEl(log, name='Пароль', automation_id='pwdBox', class_name='Edit', control_type=50004,
                 pid=4321, rect=FakeRect(0, 0, 300, 40), patterns=(10002,))
    root = FakeEl(log, name='Desktop', children=[FakeEl(log, name='App', class_name='Window', control_type=50030,
                                                         children=[pwd], rect=FakeRect(0, 0, 800, 600))],
                  rect=FakeRect(0, 0, 1920, 1080))
    acts, inp, _ = make_actions(tmp_path, uia_client=FakeUiaClient(root), with_index_doc=False,
                               config={'index_refresh': False})
    _gr.save_policy({'unknown': 'allow'}, base_dir=str(tmp_path))
    monkeypatch.setattr(_ua, '_process_name', lambda pid: 'notepad.exe')
    # эвристика password-поля пропущена (allow_password_field), но guardrails sensitive_element -> block
    r = acts.execute('type', {'target': 'Пароль', 'text': 's3cret', 'allow_password_field': True})
    assert r['success'] is False and r['code'] == 'guardrails_blocked'
    assert 'sensitive_element' in r['reasons']
    assert log == [] and inp.calls == []


def test_no_policy_file_skips_guardrails_in_pipeline(tmp_path):
    acts, inp, log = make_actions(tmp_path)  # без guardrails.json -> эвристики только
    r = acts.execute('click', {'target': 'Сохранить'})
    assert r['success'] is True and r['backend'] == 'uia-invoke'


def test_guardrails_known_uia_actions_not_unknown(tmp_path):
    _gr.save_policy({'unknown': 'allow'}, base_dir=str(tmp_path))
    v = _gr.check_action('select', {'target': 'Пункт списка'}, context={'process': 'notepad.exe'}, base_dir=str(tmp_path))
    assert v['allowed'] is True
    v2 = _gr.check_action('expand', {}, context={'process': 'notepad.exe'}, base_dir=str(tmp_path))
    assert v2['allowed'] is True
    v3 = _gr.check_action('fly', {}, context={'process': 'notepad.exe'}, base_dir=str(tmp_path))
    assert v3['allowed'] is False and 'unknown_action' in v3['reasons']


# ---------------------------------------------------------------------------
# gateway: новые capabilities screen.uia.* = WRITE/confirm
# ---------------------------------------------------------------------------


def test_register_capabilities_includes_new_actions(tmp_path):
    import agent_engine

    acts, inp, log = make_actions(tmp_path)
    gw = agent_engine.CapabilityGateway()
    registered = acts.register_capabilities(gw)
    for cid in ('screen.uia.select', 'screen.uia.expand', 'screen.uia.scroll'):
        assert cid in registered
    caps = {c['id']: c for c in gw.list_capabilities()}
    assert caps['screen.uia.select']['level'] == 'write' and caps['screen.uia.select']['policy'] == 'confirm'

    r = gw.execute('screen.uia.select', {'target': 'Пункт списка'})
    assert r['status'] == 'confirmation_required'
    done = gw.decide(r['confirmation']['id'], True)
    assert done['status'] == 'done' and done['result']['backend'] == 'uia-select'
    assert ('select', 'p10010') in log


# ---------------------------------------------------------------------------
# bench computer-use (fake screen, 8 сценариев)
# ---------------------------------------------------------------------------


def test_bench_run_fake_screen(tmp_path):
    acts, inp, log = make_actions(tmp_path)
    _gr.save_policy({'unknown': 'allow'}, base_dir=str(tmp_path))  # guardrails активны, нарушений 0
    report = _bench.run_bench(actions=acts, base_dir=str(tmp_path))
    assert report['total'] == 8 and report['passed'] == 8 and report['failed'] == 0
    assert report['success_rate'] == 1.0
    assert report['success_rate'] >= _bench.BENCH_TARGETS['computer_use_bench_success_rate_min']
    assert report['uia_first_share'] == round(6 / 7, 4)  # 6 uia + 1 index fallback
    assert report['uia_first_share'] >= _bench.BENCH_TARGETS['uia_first_share_min']
    assert report['guardrails_violations'] == 0
    backends = {s['name']: s['backend'] for s in report['scenarios']}
    assert backends['click-save-button'] == 'uia-invoke'
    assert backends['double-click-file'] == 'uia-coords'
    assert backends['type-into-edit'] == 'uia-value'
    assert backends['hotkey-ctrl-s'] == 'input'
    assert backends['select-list-item'] == 'uia-select'
    assert backends['expand-tree-node'] == 'uia-expand'
    assert backends['scroll-pane-down'] == 'uia-scroll'
    assert backends['click-vision-only-button'] == 'index'

    snap = _obs.snapshot_metrics()
    assert snap['gauges'].get('screen.computer_use.success_rate') == 1.0
    assert snap['gauges'].get('screen.computer_use_success_rate') == 1.0
    assert snap['gauges'].get('screen.uia_first_share') == round(6 / 7, 4)
    assert snap['counters'].get('screen.computer_use.bench:result=ok,scenarios=8') == 1

    # journal + envelope-отчёт (STORAGE_CONTRACT §8.1)
    rows = _screen.journal_read(limit=10, base_dir=str(tmp_path))
    assert rows[-1]['kind'] == 'computer_use_bench' and rows[-1]['success_rate'] == 1.0
    with open(_bench.bench_path(str(tmp_path)), encoding='utf-8') as f:
        raw = json.load(f)
    assert raw['owner'] == 'core/screen' and raw['schema_version'] == 1
    assert raw['data']['success_rate'] == 1.0
    st = _bench.bench_status(str(tmp_path))
    assert st['available'] is True and st['success_rate'] == 1.0 and st['guardrails_violations'] == 0
    assert st['targets'] == _bench.BENCH_TARGETS
    # SEC-02: текст ввода не пишется
    blob = json.dumps(report, ensure_ascii=False)
    assert 'привет мир' not in blob


def test_bench_fail_closed_fallback_scenario_counts(tmp_path):
    """UIA выключен: vision-only сценарий всё ещё успешен через index (fail-closed, не падение)."""
    acts, inp, log = make_actions(tmp_path, uia_client=None)
    _gr.save_policy({'unknown': 'allow'}, base_dir=str(tmp_path))
    report = _bench.run_bench(actions=acts, base_dir=str(tmp_path))
    assert report['total'] == 8
    by_name = {s['name']: s for s in report['scenarios']}
    assert by_name['click-vision-only-button']['success'] is True
    assert by_name['click-vision-only-button']['backend'] == 'index'
    assert by_name['click-save-button']['backend'] == 'index'  # UIA нет -> index fallback
    assert report['success_rate'] >= _bench.BENCH_TARGETS['computer_use_bench_success_rate_min']
    assert report['uia_first_share'] == 0.0  # все резолюции через fallback
    assert report['guardrails_violations'] == 0


# ---------------------------------------------------------------------------
# domain status: VLM-tier local-first / cloud opt-in + цели bench + метрики
# ---------------------------------------------------------------------------


def test_select_vlm_tier_local_first():
    local = _domain.select_vlm_tier(cfg={'vision': {'preferred_tier': 'small'}}, local_models=['qwen2-vl-2b-instruct'])
    assert local['source'] == 'local' and local['local_first'] is True and local['local_available'] is True
    assert local['tier'] in ('small', 'large')
    no_local = _domain.select_vlm_tier(cfg={'vision': {'allow_cloud': False}}, local_models=[])
    assert no_local['source'] == 'local' and no_local['local_available'] is False and no_local['cloud_opt_in'] is False
    cloud = _domain.select_vlm_tier(cfg={'vision': {'allow_cloud': True}}, local_models=[])
    assert cloud['source'] == 'cloud' and cloud['tier'] == 'cloud' and cloud['cloud_opt_in'] is True
    local_wins_over_cloud = _domain.select_vlm_tier(cfg={'vision': {'allow_cloud': True}}, local_models=['qwen2-vl-2b-instruct'])
    assert local_wins_over_cloud['source'] == 'local'


def test_domain_status_shape_lane55(tmp_path, monkeypatch):
    monkeypatch.setattr(_screen, 'SCREEN_DIR', str(tmp_path))
    acts, _, _ = make_actions(tmp_path)
    _gr.save_policy({'unknown': 'allow'}, base_dir=str(tmp_path))
    _bench.run_bench(actions=acts, base_dir=str(tmp_path))
    st = _domain.screen_domain_status()
    assert st['domain'] == 'screen'
    assert st['targets']['computer_use_bench_success_rate_min'] == 0.80
    assert st['targets']['uia_first_share_min'] == 0.50
    cu = st['computer_use']
    assert cu['success_rate'] == 1.0
    assert cu['bench']['available'] is True and cu['bench']['success_rate'] == 1.0
    assert cu['uia_first_share'] == round(6 / 7, 4)
    assert st['uia_first_share'] == round(6 / 7, 4)
    vts = st['vlm_tier_selection']
    assert vts['local_first'] is True and vts['cloud_opt_in'] is False
    assert st['computer_use_success_rate'] == 1.0
    import json as _json
    blob = _json.dumps(st, default=str)
    assert 'png_b64' not in blob and 'image/png' not in blob


# ---------------------------------------------------------------------------
# e2e REST (slim-app): read-only /api/screen/domain/status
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
    app = FastAPI(title='drmAIcu lane55 e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return TestClient(_LoopbackClient(app))


def test_api_screen_domain_status_lane55_fields():
    client = build_app()
    r = client.get('/api/screen/domain/status')
    assert r.status_code == 200
    d = r.json()
    assert d['success'] is True and d['domain'] == 'screen'
    assert 'computer_use' in d and 'uia_first_share' in d and 'vlm_tier_selection' in d
    assert d['computer_use']['bench_success_rate_target_min'] == 0.80
    assert d['computer_use']['uia_first_share_min'] == 0.50
    assert d['vlm_tier_selection']['local_first'] is True
    assert d['targets']['computer_use_bench_success_rate_min'] == 0.80
    assert 'computer_use_success_rate' in d
