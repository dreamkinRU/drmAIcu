# -*- coding: utf-8 -*-
"""Lane4 SCREEN-AUTO (issue #107, R-049/SCREEN-04): unit-тесты core/screen/gate.py — VLM pre-check gate.

Моки capture/vision (контракты lane4 SCREEN-CAP issue #106): capture(monitor=0) -> {"png","width","height","at"};
vision.describe(png, prompt, model=None) -> {"text","elements","model","vram_mb"}. Без реальных UIA/vision/screen.
Сценарии: match_element/bbox_center; precheck allowed; wrong_element блокируется; CRITICAL fail-closed при
недоступном capture/vision; target обязателен для CRITICAL; метрика computer_use_success_rate (gauge OBS).
"""
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core import obs as _obs  # noqa: E402
from core.screen import gate as _gate  # noqa: E402


def fake_capture(monitor=0):
    return {'png': b'\x89PNG-fake', 'width': 1920, 'height': 1080, 'at': '2026-11-28T00:00:00Z'}


def vision_match(image_png, prompt, model=None):
    return {
        'text': '{"target_found": true, "wrong_element": false, "reason": "ok"}',
        'elements': [{'name': 'Сохранить', 'role': 'Button', 'bbox': [100, 100, 200, 140], 'confidence': 0.95}],
        'model': 'qwen2-vl-fake',
        'vram_mb': 1234,
    }


def vision_wrong(image_png, prompt, model=None):
    return {
        'text': '{"target_found": false, "wrong_element": true, "reason": "похожий другой элемент"}',
        'elements': [{'name': 'Удалить', 'role': 'Button', 'bbox': [300, 100, 400, 140], 'confidence': 0.9}],
        'model': 'qwen2-vl-fake',
        'vram_mb': 1234,
    }


def vision_empty(image_png, prompt, model=None):
    return {'text': '{"target_found": false, "elements": []}', 'elements': [], 'model': 'qwen2-vl-fake', 'vram_mb': 1000}


def _raising_capture(monitor=0):
    raise RuntimeError('no display')


def _raising_vision(image_png, prompt, model=None):
    raise RuntimeError('no vlm')


@pytest.fixture(autouse=True)
def _clean_obs():
    _obs.reset()
    yield


def test_normalize_and_match_element():
    assert _gate.normalize('  Кнопка  "Сохранить"! ') == 'кнопка сохранить'
    els = [
        {'name': 'Отмена', 'bbox': [0, 0, 10, 10]},
        {'name': 'Сохранить файл', 'role': 'Button', 'bbox': [100, 100, 200, 140], 'confidence': 0.9},
    ]
    el, score = _gate.match_element(els, 'Сохранить')
    assert el is not None and el['name'] == 'Сохранить файл' and score >= _gate.MIN_MATCH_SCORE
    el2, score2 = _gate.match_element(els, 'Несуществующая цель')
    assert el2 is None and score2 < _gate.MIN_MATCH_SCORE
    assert _gate.match_element([], 'x') == (None, 0.0)


def test_bbox_center():
    assert _gate.bbox_center({'bbox': [100, 100, 200, 140]}) == (150, 120)
    assert _gate.bbox_center({'bbox': [0, 0, 0, 0]}) == (0, 0)
    assert _gate.bbox_center({'bbox': [1, 2]}) is None
    assert _gate.bbox_center({}) is None


def test_precheck_allowed_with_coords():
    g = _gate.VisualGate(capture_fn=fake_capture, vision_fn=vision_match)
    v = g.precheck({'action': 'click', 'target': 'Сохранить', 'critical': False})
    assert v['allowed'] is True and v['reason'] == 'ok'
    assert v['coords'] == [150, 120]
    assert v['model'] == 'qwen2-vl-fake' and v['vram_mb'] == 1234
    snap = _obs.snapshot_metrics()
    assert snap['counters'].get('screen.gate.check:critical=no,result=passed') == 1


def test_precheck_wrong_element_blocked():
    g = _gate.VisualGate(capture_fn=fake_capture, vision_fn=vision_wrong)
    v = g.precheck({'action': 'delete', 'target': 'Сохранить', 'critical': True})
    assert v['allowed'] is False and v['reason'] == 'wrong_element'
    snap = _obs.snapshot_metrics()
    assert snap['counters'].get('screen.gate.check:critical=yes,result=blocked') == 1


def test_precheck_target_not_found_blocked():
    g = _gate.VisualGate(capture_fn=fake_capture, vision_fn=vision_empty)
    v = g.precheck({'action': 'click', 'target': 'Сохранить', 'critical': False})
    assert v['allowed'] is False and v['reason'] == 'target_not_found'


def test_precheck_critical_requires_target():
    g = _gate.VisualGate(capture_fn=fake_capture, vision_fn=vision_match)
    v = g.precheck({'action': 'delete', 'critical': True})
    assert v['allowed'] is False and v['reason'] == 'target_required'


def test_precheck_no_target_non_critical_allowed():
    g = _gate.VisualGate(capture_fn=fake_capture, vision_fn=vision_match)
    v = g.precheck({'action': 'scroll', 'critical': False})
    assert v['allowed'] is True and v['reason'] == 'no_target'


def test_precheck_critical_fail_closed_on_capture_error():
    g = _gate.VisualGate(capture_fn=_raising_capture, vision_fn=vision_match)
    v = g.precheck({'action': 'delete', 'target': 'Корзина', 'critical': True})
    assert v['allowed'] is False and v['reason'] == 'capture_failed'


def test_precheck_critical_fail_closed_on_vision_error():
    g = _gate.VisualGate(capture_fn=fake_capture, vision_fn=_raising_vision)
    v = g.precheck({'action': 'delete', 'target': 'Корзина', 'critical': True})
    assert v['allowed'] is False and v['reason'] == 'vision_failed'


def test_precheck_non_critical_best_effort_on_vision_error():
    g = _gate.VisualGate(capture_fn=fake_capture, vision_fn=_raising_vision)
    v = g.precheck({'action': 'click', 'target': 'Сохранить', 'critical': False})
    assert v['allowed'] is True and v['reason'] == 'vision_failed'


def test_success_rate_gauge_and_stats():
    g = _gate.VisualGate(capture_fn=fake_capture, vision_fn=vision_match)
    for _ in range(3):
        g.precheck({'action': 'click', 'target': 'Сохранить', 'critical': False})
    g2 = _gate.VisualGate(capture_fn=fake_capture, vision_fn=vision_empty)
    g2.precheck({'action': 'click', 'target': 'Нет', 'critical': False})
    stats = g.gate_stats()
    assert stats['passed'] == 3 and stats['blocked'] == 1 and stats['total'] == 4
    assert stats['success_rate'] == 0.75
    snap = _obs.snapshot_metrics()
    assert snap['gauges'].get('screen.computer_use_success_rate') == 0.75
    assert stats['target_min'] == 0.60


def test_parse_vision_text_json_and_fenced():
    assert _gate._parse_vision_text('{"target_found": true}') == {'target_found': True}
    assert _gate._parse_vision_text('```json\n{"a": 1}\n```') == {'a': 1}
    assert _gate._parse_vision_text('префикс {"b": 2} суффикс') == {'b': 2}
    assert _gate._parse_vision_text('нет json') == {}
    assert _gate._parse_vision_text('') == {}
