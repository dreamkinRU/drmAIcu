# -*- coding: utf-8 -*-
"""core.screen.gate — lane4 SCREEN-AUTO Phase C (issue #107): R-049 / SCREEN-04 CRITICAL-step visual validation gate.

VLM pre-check перед CRITICAL-шагами (удаление, необратимые/неожиданные операции, системные изменения):
модель видит экран (core.screen.capture, контракт lane4 SCREEN-CAP issue #106) и валидирует цель
(«только потом — отдельное подтверждение владельца», ADR-13). wrong-element блокируется fail-closed.

Контракты внешних модулей (lazy import, только чтение): capture(monitor=0) -> {"png", "width", "height", "at"};
vision.describe(image_png, prompt, model=None) -> {"text", "elements", "model", "vram_mb"}.
Модуль stdlib-only на import; метрики — core.obs (screen.gate.*, gauge screen.computer_use_success_rate,
цель Phase C ≥ 60%); никаких скриншотов на диск (только в VRAM/ ОЗУ процесса VLM).
"""
import json
import threading
import time
from datetime import datetime, timezone

from core import obs as _obs

GATE_TARGET_SUCCESS_RATE = 0.60
MIN_MATCH_SCORE = 0.5

LOCATE_PROMPT = (
    'На этом скриншоте найди видимый UI-элемент, соответствующий цели: "{target}". '
    'Верни СТРОГО JSON: {"elements": [{"name": "...", "role": "...", "bbox": [x0, y0, x1, y1], "confidence": 0..1}]}. '
    'Если подходящего элемента нет — "elements": []. Координаты bbox — в пикселях скриншота.'
)

PRECHECK_PROMPT = (
    'Перед CRITICAL-действием "{action}" над целью "{target}" проверь скриншот: целевой элемент действительно '
    'присутствует и на экране нет похожего другого элемента (wrong-element). '
    'Верни СТРОГО JSON: {"target_found": true|false, "wrong_element": true|false, "reason": "...", '
    '"elements": [{"name": "...", "role": "...", "bbox": [x0, y0, x1, y1], "confidence": 0..1}]}.'
)


def _ts():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def normalize(text):
    """Нормализация для сопоставления цели VLM-элемента: lower, collapse whitespace/punct."""
    s = str(text or '').strip().lower()
    out = []
    prev_space = False
    for ch in s:
        if ch.isalnum():
            out.append(ch)
            prev_space = False
        elif not prev_space:
            out.append(' ')
            prev_space = True
    return ''.join(out).strip()


def element_score(element, target):
    """Скор сопоставления элемента цели: 1.0 точное, 0.8 вхождение, иначе 0. Учитывает name/label/role."""
    t = normalize(target)
    if not t:
        return 0.0
    best = 0.0
    for field in ('name', 'label', 'role', 'automation_id'):
        cand = normalize(element.get(field) if isinstance(element, dict) else None)
        if not cand:
            continue
        if cand == t:
            best = max(best, 1.0)
        elif t in cand or cand in t:
            best = max(best, 0.8)
    return best


def match_element(elements, target):
    """Лучший элемент под цель: (element|None, score). elements — список dict из vision.describe."""
    best_el, best_score = None, 0.0
    for el in elements or []:
        if not isinstance(el, dict):
            continue
        score = element_score(el, target)
        conf = el.get('confidence')
        if isinstance(conf, (int, float)) and not isinstance(conf, bool):
            score *= max(0.0, min(1.0, float(conf)))
        if score > best_score:
            best_el, best_score = el, score
    if best_el is not None and best_score >= MIN_MATCH_SCORE:
        return best_el, best_score
    return None, best_score


def bbox_center(element):
    """Центр bbox [x0, y0, x1, y1] -> (x, y) int. None при некорректном bbox."""
    bbox = (element or {}).get('bbox')
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        x0, y0, x1, y1 = (float(v) for v in bbox)
    except (TypeError, ValueError):
        return None
    return int(round((x0 + x1) / 2)), int(round((y0 + y1) / 2))


def _parse_vision_text(text):
    """VLM может вернуть JSON в text — распарсить (best-effort)."""
    t = str(text or '').strip()
    if not t:
        return {}
    if t.startswith('```'):
        lines = t.split('\n')
        t = '\n'.join(lines[1:-1] if lines[-1].strip().startswith('```') else lines[1:])
    try:
        data = json.loads(t)
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        start = t.find('{')
        end = t.rfind('}')
        if start >= 0 and end > start:
            try:
                data = json.loads(t[start:end + 1])
                return data if isinstance(data, dict) else {}
            except (ValueError, TypeError):
                return {}
    return {}


def _default_capture():
    from core.screen.capture import capture
    return lambda monitor=0: capture(monitor=monitor)


def _default_vision():
    from core.screen.vision import describe
    return lambda image_png, prompt, model=None: describe(image_png, prompt, model=model)


def capture_available():
    try:
        from core.screen import capture  # noqa: F401
        return hasattr(capture, 'capture')
    except Exception:
        return False


def vision_available():
    try:
        from core.screen import vision  # noqa: F401
        return hasattr(vision, 'describe')
    except Exception:
        return False


class VisualGate:
    """VLM pre-check gate (R-049). Fail-closed для critical: без capture/vision CRITICAL блокируется."""

    def __init__(self, capture_fn=None, vision_fn=None, model=None):
        self._capture_fn = capture_fn
        self._vision_fn = vision_fn
        self._model = model
        self._lock = threading.Lock()
        self._capture_impl = None
        self._vision_impl = None
        self._capture_failed = False
        self._vision_failed = False

    def _capture(self):
        if self._capture_fn is not None:
            return self._capture_fn
        if self._capture_failed:
            return None
        if self._capture_impl is None:
            try:
                self._capture_impl = _default_capture()
            except Exception:
                self._capture_failed = True
                return None
        return self._capture_impl

    def _vision(self):
        if self._vision_fn is not None:
            return self._vision_fn
        if self._vision_failed:
            return None
        if self._vision_impl is None:
            try:
                self._vision_impl = _default_vision()
            except Exception:
                self._vision_failed = True
                return None
        return self._vision_impl

    def available(self):
        return self._capture() is not None and self._vision() is not None

    def precheck(self, step):
        """
        VLM pre-check шага. step: {'action': str, 'target': str|None, 'critical': bool, 'monitor': int}.
        -> {'allowed': bool, 'reason': str, 'action', 'target', 'critical', 'element', 'coords',
            'match_score', 'model', 'vram_mb', 'elapsed_ms'}.
        """
        step = step if isinstance(step, dict) else {}
        action = str(step.get('action') or '').strip()
        target = str(step.get('target') or '').strip() or None
        critical = bool(step.get('critical'))
        monitor = step.get('monitor') or 0
        t0 = time.perf_counter()
        base = {'action': action, 'target': target, 'critical': critical,
                'element': None, 'coords': None, 'match_score': 0.0,
                'model': None, 'vram_mb': None}

        def _finish(allowed, reason):
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
            verdict = dict(base)
            verdict.update({'allowed': bool(allowed), 'reason': reason, 'elapsed_ms': elapsed_ms})
            result_label = 'passed' if allowed else 'blocked'
            _obs.inc('screen.gate.check', result=result_label, critical='yes' if critical else 'no')
            self._update_success_rate()
            _obs.emit('screen.gate.precheck',
                      'gate %s: %s target=%s (%s)' % (result_label, action or '?', target or '-', reason),
                      level='info' if allowed else 'warning',
                      action=action, target=target, critical=critical, reason=reason)
            return verdict

        if not action:
            base['reason'] = 'empty_action'
            return _finish(False, 'empty_action')
        if critical and not target:
            return _finish(False, 'target_required')
        if not target:
            return _finish(True, 'no_target')

        capture = self._capture()
        vision = self._vision()
        if capture is None or vision is None:
            reason = 'vision_unavailable'
            if critical:
                return _finish(False, reason)
            return _finish(True, reason)
        try:
            shot = capture(monitor=monitor)
            png = shot.get('png')
            width = shot.get('width')
            height = shot.get('height')
        except Exception as e:
            reason = 'capture_failed'
            _obs.emit('screen.gate.precheck', 'capture failed: %s' % str(e)[:120], level='warning')
            if critical:
                return _finish(False, reason)
            return _finish(True, reason)
        if not png:
            if critical:
                return _finish(False, 'capture_empty')
            return _finish(True, 'capture_empty')

        prompt = (PRECHECK_PROMPT.replace('{action}', action).replace('{target}', target) if critical
                  else LOCATE_PROMPT.replace('{target}', target))
        try:
            res = vision(png, prompt, model=self._model)
        except Exception as e:
            _obs.emit('screen.gate.precheck', 'vision failed: %s' % str(e)[:120], level='warning')
            if critical:
                return _finish(False, 'vision_failed')
            return _finish(True, 'vision_failed')
        res = res if isinstance(res, dict) else {}
        parsed = _parse_vision_text(res.get('text'))
        elements = res.get('elements')
        if not isinstance(elements, list) or not elements:
            elements = parsed.get('elements')
        elements = elements if isinstance(elements, list) else []
        base['model'] = res.get('model') or parsed.get('model')
        base['vram_mb'] = res.get('vram_mb')

        wrong_element = bool(parsed.get('wrong_element'))
        target_found = parsed.get('target_found')
        el, score = match_element(elements, target)
        base['match_score'] = round(score, 3)
        if el is not None:
            base['element'] = el
            center = bbox_center(el)
            if center is not None:
                base['coords'] = list(center)
            if not wrong_element and (target_found is not False):
                return _finish(True, 'ok')
            return _finish(False, 'wrong_element')
        if elements and target_found is False:
            return _finish(False, 'wrong_element')
        if elements:
            return _finish(False, 'target_not_found')
        return _finish(False, 'target_not_found')

    def _update_success_rate(self):
        stats = self.gate_stats()
        total = stats['passed'] + stats['blocked']
        rate = (stats['passed'] / total) if total else None
        if rate is not None:
            _obs.gauge('screen.computer_use_success_rate', round(rate, 4))
        _obs.gauge('screen.gate.checks', total)

    def gate_stats(self):
        """{'passed', 'blocked', 'success_rate'} из counters OBS (screen.gate.check:...)."""
        snap = _obs.snapshot_metrics()
        passed = blocked = 0
        for key, value in (snap.get('counters') or {}).items():
            if not key.startswith('screen.gate.check:'):
                continue
            if 'result=passed' in key:
                passed += int(value)
            elif 'result=blocked' in key:
                blocked += int(value)
        total = passed + blocked
        return {'passed': passed, 'blocked': blocked, 'total': total,
                'success_rate': round(passed / total, 4) if total else None,
                'target_min': GATE_TARGET_SUCCESS_RATE}


_GATE = None
_LOCK = threading.Lock()


def get_gate():
    global _GATE
    with _LOCK:
        if _GATE is None:
            _GATE = VisualGate()
        return _GATE


def reset_gate():
    global _GATE
    with _LOCK:
        _GATE = None
