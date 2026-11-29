# -*- coding: utf-8 -*-
"""core.screen.automation — lane4 SCREEN-AUTO Phase C (issue #107): R-048 / SCREEN-03 OS automation layer.

Гибрид UIA-first + vision-fallback: UIA (comtypes UIAutomationClient, Windows) → vision-fallback
(core.screen.capture + core.screen.vision, контракты lane4 SCREEN-CAP issue #106 — только чтение,
lazy import) → raw coordinates. Ввод — pyautogui/pyperclip (lazy), win32api/xdotool опционально.

КАЖДОЕ действие — capability `screen.*` через Capability Gateway (R-018): permission screen.write →
WRITE/confirm (batch-цепочки выполняются только после подтверждения), screen.delete → CRITICAL
(confirmation token, single-use TTL 15 мин). Автономный режим запрещён: params.autonomous отклоняется.
CRITICAL-шаги проходят VLM pre-check (core.screen.gate, R-049) — wrong-element блокируется.

Метрики — core.obs (screen.action.*), журнал — data/screen/automation.jsonl (redaction SEC-02,
никогда не пишем содержимое ввода: только action/результат/координаты). Модуль stdlib-only на import.
"""
import json
import os
import shutil
import sys
import threading
import time
from datetime import datetime, timezone

from core import obs as _obs
from core.screen import gate as _gate

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCREEN_DIR = os.path.join(BASE, 'data', 'screen')
JOURNAL_PATH = os.path.join(SCREEN_DIR, 'automation.jsonl')

MAX_TEXT_LEN = 2000
MAX_CLIPBOARD_LEN = 10000
MAX_BATCH_STEPS = 50
MIN_INTERVAL_SEC = 0.05

KEYS = frozenset({
    'enter', 'esc', 'escape', 'tab', 'space', 'backspace', 'delete', 'del', 'insert',
    'home', 'end', 'pageup', 'pagedown', 'up', 'down', 'left', 'right',
    'ctrl', 'alt', 'shift', 'win', 'cmd', 'meta',
    'f1', 'f2', 'f3', 'f4', 'f5', 'f6', 'f7', 'f8', 'f9', 'f10', 'f11', 'f12',
} | {chr(c) for c in range(ord('a'), ord('z') + 1)} | {str(d) for d in range(10)})


def _ts():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _redact(value):
    """SEC-02 redaction (lazy, без cycle: api -> routes -> core.screen)."""
    try:
        from api.shared import redact_text
        return redact_text(value)
    except Exception:
        return str(value or '')


def _try_import(name):
    try:
        __import__(name)
        return True
    except Exception:
        return False


def capability_schema(action):
    """JSON Schema params для capability screen.<action> (валидируется Capability Gateway, R-018)."""
    spec = ACTION_SPECS[action]
    props = {
        'target': {'type': 'string'},
        'monitor': {'type': 'number', 'minimum': 0, 'maximum': 7},
        'autonomous': {'type': 'boolean'},
    }
    if spec.get('point'):
        props['x'] = {'type': 'number', 'minimum': 0}
        props['y'] = {'type': 'number', 'minimum': 0}
        props['button'] = {'type': 'string', 'enum': ['left', 'right', 'middle']}
    if spec.get('to'):
        props['to_x'] = {'type': 'number', 'minimum': 0}
        props['to_y'] = {'type': 'number', 'minimum': 0}
    if action == 'scroll':
        props['amount'] = {'type': 'number', 'minimum': -100, 'maximum': 100}
    if spec.get('text'):
        props['text'] = {'type': 'string'}
        if action == 'type':
            props['interval'] = {'type': 'number', 'minimum': 0, 'maximum': 0.5}
    if spec.get('keys'):
        props['keys'] = {'type': 'array', 'minItems': 1, 'maxItems': 4, 'items': {'type': 'string'}}
    if spec.get('key'):
        props['key'] = {'type': 'string'}
    if spec.get('batch'):
        props['steps'] = {'type': 'array', 'minItems': 1, 'maxItems': MAX_BATCH_STEPS,
                          'items': {'type': 'object'}}
    return {'type': 'object', 'properties': props}


ACTION_SPECS = {
    'click':         {'permission': 'screen.write', 'critical': False, 'point': True,
                      'description': 'Клик мышью (по координатам x/y или по target: UIA-first, vision-fallback)'},
    'double_click':  {'permission': 'screen.write', 'critical': False, 'point': True,
                      'description': 'Двойной клик мышью'},
    'move':          {'permission': 'screen.write', 'critical': False, 'point': True,
                      'description': 'Переместить курсор'},
    'drag':          {'permission': 'screen.write', 'critical': False, 'point': True, 'to': True,
                      'description': 'Drag: из (x, y) в (to_x, to_y)'},
    'scroll':        {'permission': 'screen.write', 'critical': False,
                      'description': 'Скролл (amount, опц. x/y позиции курсора)'},
    'type':          {'permission': 'screen.write', 'critical': False, 'text': True,
                      'description': 'Ввод текста (typewrite, без логирования содержимого)'},
    'hotkey':        {'permission': 'screen.write', 'critical': False, 'keys': True,
                      'description': 'Горячая клавиша (keys, allowlist)'},
    'press':         {'permission': 'screen.write', 'critical': False, 'key': True,
                      'description': 'Нажатие одной клавиши (allowlist)'},
    'clipboard_set': {'permission': 'screen.write', 'critical': False, 'text': True,
                      'description': 'Запись в буфер обмена (pyperclip, без логирования содержимого)'},
    'clipboard_get': {'permission': 'screen.write', 'critical': False,
                      'description': 'Чтение буфера обмена (WRITE: буфер может содержать секреты)'},
    'delete':        {'permission': 'screen.delete', 'critical': True,
                      'description': 'CRITICAL: удаление в UI (Delete) — VLM pre-check + confirmation token'},
    'batch':         {'permission': 'screen.write', 'critical': False, 'batch': True,
                      'description': 'Batch-цепочка шагов (только после подтверждения WRITE, fail-fast)'},
}


def validate_action_params(action, params, width=None, height=None):
    """Кастомная валидация сверх gateway schema. -> список ошибок (пустой = ок)."""
    spec = ACTION_SPECS.get(action)
    if spec is None:
        return ['unknown action: %r' % (action,)]
    errors = []
    params = params if isinstance(params, dict) else {}
    if params.get('autonomous'):
        errors.append('autonomous mode is disabled (no autonomous execution)')
    target = params.get('target')
    has_xy = params.get('x') is not None and params.get('y') is not None
    if spec.get('point') and not has_xy and not target:
        errors.append('point action requires x/y or target')
    if has_xy:
        try:
            x, y = float(params.get('x')), float(params.get('y'))
        except (TypeError, ValueError):
            errors.append('x/y must be numbers')
        else:
            if width and height and not (0 <= x < float(width) and 0 <= y < float(height)):
                errors.append('x/y out of screen bounds (%s x %s)' % (width, height))
    if spec.get('to'):
        if params.get('to_x') is None or params.get('to_y') is None:
            errors.append('drag requires to_x/to_y')
    if spec.get('text'):
        text = params.get('text')
        if not isinstance(text, str) or not text:
            errors.append('text required (string)')
        else:
            limit = MAX_CLIPBOARD_LEN if action == 'clipboard_set' else MAX_TEXT_LEN
            if len(text) > limit:
                errors.append('text too long (%d > %d)' % (len(text), limit))
    if spec.get('keys'):
        keys = params.get('keys')
        if not isinstance(keys, list) or not keys:
            errors.append('keys required (array 1..4)')
        else:
            for k in keys:
                if str(k).lower() not in KEYS:
                    errors.append('key not in allowlist: %r' % (k,))
    if spec.get('key'):
        if str(params.get('key') or '').lower() not in KEYS:
            errors.append('key not in allowlist: %r' % (params.get('key'),))
    if spec.get('batch'):
        steps = params.get('steps')
        if not isinstance(steps, list) or not (1 <= len(steps) <= MAX_BATCH_STEPS):
            errors.append('steps required (array 1..%d)' % MAX_BATCH_STEPS)
        else:
            for i, step in enumerate(steps):
                if not isinstance(step, dict):
                    errors.append('steps[%d] must be an object' % i)
                    continue
                sub_action = str(step.get('action') or '')
                if sub_action == 'batch':
                    errors.append('steps[%d]: nested batch not allowed' % i)
                    continue
                sub_errors = validate_action_params(sub_action, step.get('params') or {}, width, height)
                for e in sub_errors:
                    errors.append('steps[%d]: %s' % (i, e))
    return errors


class PyAutoGUIInput:
    """Реальный ввод: pyautogui (mouse/keys) + pyperclip (clipboard). FAILSAFE=True (угол экрана — abort)."""

    name = 'pyautogui'

    def __init__(self):
        import pyautogui
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.05
        self._pg = pyautogui

    def size(self):
        w, h = self._pg.size()
        return int(w), int(h)

    def click(self, x, y, button='left'):
        self._pg.click(int(x), int(y), button=button)

    def double_click(self, x, y, button='left'):
        self._pg.doubleClick(int(x), int(y), button=button)

    def move(self, x, y):
        self._pg.moveTo(int(x), int(y))

    def drag(self, x, y, to_x, to_y):
        self._pg.moveTo(int(x), int(y))
        self._pg.dragTo(int(to_x), int(to_y), button='left')

    def scroll(self, amount, x=None, y=None):
        if x is not None and y is not None:
            self._pg.moveTo(int(x), int(y))
        self._pg.scroll(int(amount))

    def typewrite(self, text, interval=0.01):
        self._pg.typewrite(text, interval=interval)

    def hotkey(self, keys):
        self._pg.hotkey(*[str(k).lower() for k in keys])

    def press(self, key):
        self._pg.press(str(key).lower())

    def set_clipboard(self, text):
        import pyperclip
        pyperclip.copy(text)

    def get_clipboard(self):
        import pyperclip
        return pyperclip.paste()


class UIABackend:
    """UIA-first (Windows): comtypes UIAutomationClient, обход дерева с лимитом глубины/узлов.

    client — опциональная инъекция UIA-клиента (тесты/аудит R-085); по умолчанию comtypes UIAutomationClient."""

    name = 'uia'

    def __init__(self, max_depth=6, max_nodes=200, client=None):
        if client is None:
            import comtypes.client
            client = comtypes.client.CreateObject('UIAutomationClient')
        self._client = client
        self._max_depth = max_depth
        self._max_nodes = max_nodes

    @staticmethod
    def _el_info(el, depth):
        """Read-only атрибуты элемента UIA: {'name','automation_id','class_name','control_type','rect','depth'}."""
        info = {'depth': int(depth), 'name': '', 'automation_id': '', 'class_name': '',
                'control_type': None, 'rect': None, 'process_id': None}
        for field, attr in (('name', 'CurrentName'), ('automation_id', 'CurrentAutomationId'),
                            ('class_name', 'CurrentClassName')):
            try:
                info[field] = str(getattr(el, attr) or '')
            except Exception:
                pass
        try:
            info['control_type'] = int(el.CurrentControlType)
        except Exception:
            pass
        try:
            info['process_id'] = int(el.CurrentProcessId)
        except Exception:
            pass
        try:
            rect = el.CurrentBoundingRectangle
            info['rect'] = {'left': int(rect.left), 'top': int(rect.top),
                            'right': int(rect.right), 'bottom': int(rect.bottom)}
        except Exception:
            pass
        return info

    def walk(self, max_depth=None, max_nodes=None):
        """BFS read-only обход UIA-дерева (enumeration только, без Invoke): yield _el_info(el, depth)."""
        TREE_SCOPE_CHILDREN = 2
        max_depth = self._max_depth if max_depth is None else int(max_depth)
        max_nodes = self._max_nodes if max_nodes is None else int(max_nodes)
        root = self._client.GetRootElement()
        queue = [(root, 0)]
        visited = 0
        while queue and visited < max_nodes:
            el, depth = queue.pop(0)
            visited += 1
            yield self._el_info(el, depth)
            if depth < max_depth:
                try:
                    for child in el.FindAll(TREE_SCOPE_CHILDREN, self._client.CreateTrueCondition()):
                        queue.append((child, depth + 1))
                except Exception:
                    pass

    def find(self, target):
        """-> {'x', 'y', 'name', 'automation_id'} центр первого совпадения по Name/AutomationId или None."""
        TREE_SCOPE_CHILDREN = 2
        root = self._client.GetRootElement()
        queue = [(root, 0)]
        visited = 0
        needle = _gate.normalize(target)
        while queue and visited < self._max_nodes:
            el, depth = queue.pop(0)
            visited += 1
            try:
                name = _gate.normalize(el.CurrentName)
                aid = _gate.normalize(el.CurrentAutomationId)
            except Exception:
                name = aid = ''
            if needle and (name == needle or (aid and (needle in name or needle in aid or name in needle))):
                try:
                    rect = el.CurrentBoundingRectangle
                    return {'x': int((rect.left + rect.right) / 2), 'y': int((rect.top + rect.bottom) / 2),
                            'name': el.CurrentName, 'automation_id': el.CurrentAutomationId}
                except Exception:
                    return None
            if depth < self._max_depth:
                try:
                    for child in el.FindAll(TREE_SCOPE_CHILDREN, self._client.CreateTrueCondition()):
                        queue.append((child, depth + 1))
                except Exception:
                    pass
        return None


class OSAutomation:
    """
    OS automation layer (R-048). Все действия — через capabilities `screen.*` (register_capabilities),
    ввод — через input backend (по умолчанию pyautogui, lazy). Безопасность: autonomous=off,
    abort event (fail-safe), throttle, bounds-check координат, CRITICAL → gate.precheck (fail-closed).
    """

    def __init__(self, input_backend=None, uia=None, capture_fn=None, vision_fn=None,
                 gate=None, journal_path=JOURNAL_PATH, min_interval_sec=MIN_INTERVAL_SEC):
        self._input_backend = input_backend
        self._uia = uia
        self._capture_fn = capture_fn
        self._vision_fn = vision_fn
        self._gate = gate
        self._journal_path = journal_path
        self._min_interval = float(min_interval_sec)
        self._abort = threading.Event()
        self._lock = threading.Lock()
        self._last_action_ts = 0.0
        self._input_failed = False
        self._uia_failed = False
        self._capture_impl = None
        self._vision_impl = None
        self._capture_failed = False
        self._vision_failed = False

    # --- lazy backends -------------------------------------------------------

    def _input(self):
        if self._input_backend is not None:
            return self._input_backend
        if self._input_failed:
            return None
        try:
            self._input_backend = PyAutoGUIInput()
        except Exception:
            self._input_failed = True
            return None
        return self._input_backend

    def _uia_backend(self):
        if self._uia is not None:
            return self._uia
        if self._uia_failed or sys.platform != 'win32':
            return None
        try:
            self._uia = UIABackend()
        except Exception:
            self._uia_failed = True
            return None
        return self._uia

    def _capture(self):
        if self._capture_fn is not None:
            return self._capture_fn
        if self._capture_failed:
            return None
        if self._capture_impl is None:
            try:
                self._capture_impl = _gate._default_capture()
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
                self._vision_impl = _gate._default_vision()
            except Exception:
                self._vision_failed = True
                return None
        return self._vision_impl

    def _gate_obj(self):
        if self._gate is not None:
            return self._gate
        return _gate.get_gate()

    # --- info / journal ------------------------------------------------------

    def backend_info(self):
        return {
            'pyautogui': {'available': _try_import('pyautogui')},
            'pyperclip': {'available': _try_import('pyperclip')},
            'uia_comtypes': {'available': sys.platform == 'win32' and _try_import('comtypes')},
            'win32api': {'available': _try_import('win32api')},
            'xdotool': {'available': sys.platform.startswith('linux') and bool(shutil.which('xdotool'))},
            'capture': {'available': _gate.capture_available()},
            'vision': {'available': _gate.vision_available()},
        }

    def screen_size_safe(self, monitor=0):
        try:
            capture = self._capture()
            if capture is not None:
                shot = capture(monitor=monitor)
                return {'width': shot.get('width'), 'height': shot.get('height'), 'monitor': monitor}
        except Exception:
            pass
        inp = self._input()
        if inp is not None:
            try:
                w, h = inp.size()
                return {'width': w, 'height': h, 'monitor': monitor}
            except Exception:
                pass
        return None

    def journal_append(self, entry):
        path = self._journal_path
        if not path:
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            row = {'ts': _ts()}
            for k, v in (entry or {}).items():
                row[k] = _redact(v) if isinstance(v, str) else v
            with open(path, 'a', encoding='utf-8') as f:
                f.write(json.dumps(row, ensure_ascii=False) + '\n')
        except OSError:
            pass

    def journal_read(self, limit=50):
        path = self._journal_path
        rows = []
        try:
            with open(path, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict):
                        for k, v in row.items():
                            if isinstance(v, str):
                                row[k] = _redact(v)
                        rows.append(row)
        except OSError:
            return []
        try:
            limit = max(1, min(int(limit), 500))
        except (TypeError, ValueError):
            limit = 50
        return rows[-limit:]

    # --- abort / throttle ----------------------------------------------------

    def abort(self):
        self._abort.set()
        return True

    def clear_abort(self):
        self._abort.clear()

    def abort_set(self):
        return self._abort.is_set()

    def _throttle(self):
        with self._lock:
            now = time.monotonic()
            wait = self._min_interval - (now - self._last_action_ts)
            if wait > 0:
                time.sleep(wait)
            self._last_action_ts = time.monotonic()

    # --- point resolution ----------------------------------------------------

    def _resolve_point(self, params, gate_result=None):
        """(x, y) из params или target: UIA-first → vision-fallback. -> ((x, y), backend)|(None, None)."""
        if params.get('x') is not None and params.get('y') is not None:
            return (int(params['x']), int(params['y'])), 'coords'
        target = str(params.get('target') or '').strip()
        if not target:
            return None, None
        uia = self._uia_backend()
        if uia is not None:
            try:
                el = uia.find(target)
            except Exception:
                el = None
            if el:
                return (int(el['x']), int(el['y'])), 'uia'
        if gate_result and gate_result.get('coords'):
            return (int(gate_result['coords'][0]), int(gate_result['coords'][1])), 'vision-gate'
        capture = self._capture()
        vision = self._vision()
        if capture is not None and vision is not None:
            try:
                shot = capture(monitor=params.get('monitor') or 0)
                res = vision(shot.get('png'), _gate.LOCATE_PROMPT.replace('{target}', target))
                elements = res.get('elements') if isinstance(res, dict) else None
                el, _score = _gate.match_element(elements or [], target)
                center = _gate.bbox_center(el) if el else None
                if center is not None:
                    return center, 'vision'
            except Exception:
                pass
        return None, None

    # --- execution -----------------------------------------------------------

    def _perform(self, action, params, point):
        inp = self._input()
        if inp is None:
            return {'success': False, 'error': 'input backend unavailable (pyautogui not installed)'}
        try:
            if action == 'click':
                inp.click(point[0], point[1], button=params.get('button') or 'left')
            elif action == 'double_click':
                inp.double_click(point[0], point[1], button=params.get('button') or 'left')
            elif action == 'move':
                inp.move(point[0], point[1])
            elif action == 'drag':
                inp.drag(point[0], point[1], params.get('to_x'), params.get('to_y'))
            elif action == 'scroll':
                inp.scroll(int(params.get('amount') or 0),
                           x=params.get('x'), y=params.get('y'))
            elif action == 'type':
                inp.typewrite(params.get('text') or '', interval=float(params.get('interval') or 0.01))
            elif action == 'hotkey':
                inp.hotkey(list(params.get('keys') or []))
            elif action == 'press':
                inp.press(params.get('key'))
            elif action == 'clipboard_set':
                inp.set_clipboard(params.get('text') or '')
            elif action == 'clipboard_get':
                return {'success': True, 'text': inp.get_clipboard()}
            elif action == 'delete':
                inp.press('delete')
            else:
                return {'success': False, 'error': 'unknown action: %r' % (action,)}
            return {'success': True}
        except Exception as e:
            return {'success': False, 'error': str(e)[:200]}

    def execute(self, action, params=None):
        """Одно действие (handler capability screen.<action>). Без confirmation решает gateway."""
        params = params if isinstance(params, dict) else {}
        t0 = time.perf_counter()
        action = str(action or '').strip()
        spec = ACTION_SPECS.get(action)
        if spec is None:
            return {'success': False, 'code': 'unknown_action', 'error': 'unknown action: %r' % (action,)}
        if params.get('autonomous'):
            _obs.inc('screen.action', action=action, result='rejected')
            _obs.emit('screen.action', 'autonomous mode rejected: %s' % action, level='warning', action=action)
            return {'success': False, 'code': 'autonomous_disabled',
                    'error': 'autonomous mode is disabled: every screen action requires explicit confirmation'}
        if self._abort.is_set():
            return {'success': False, 'code': 'aborted', 'error': 'abort flag set (fail-safe)'}
        screen = self.screen_size_safe(params.get('monitor') or 0) or {}
        width, height = screen.get('width'), screen.get('height')
        errors = validate_action_params(action, params, width, height)
        if errors:
            _obs.inc('screen.action', action=action, result='invalid')
            return {'success': False, 'code': 'invalid_params', 'errors': errors, 'error': '; '.join(errors)}
        self._throttle()
        target = str(params.get('target') or '').strip() or None
        critical = bool(spec['critical'])
        gate_result = None
        if critical or target:
            gate_result = self._gate_obj().precheck({
                'action': action, 'target': target, 'critical': critical,
                'monitor': params.get('monitor') or 0,
            })
            if not gate_result.get('allowed'):
                _obs.inc('screen.action', action=action, result='blocked')
                self.journal_append({'action': action, 'result': 'blocked',
                                     'reason': gate_result.get('reason'), 'critical': critical})
                return {'success': False, 'code': 'gate_blocked', 'reason': gate_result.get('reason'),
                        'gate': gate_result}
        point = None
        backend = None
        if spec.get('point'):
            point, backend = self._resolve_point(params, gate_result)
            if point is None:
                _obs.inc('screen.action', action=action, result='error')
                return {'success': False, 'code': 'target_not_resolved',
                        'error': 'cannot resolve point: provide x/y or a resolvable target'}
        detail = self._perform(action, params, point)
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        ok = bool(detail.get('success'))
        _obs.inc('screen.action', action=action, result='ok' if ok else 'error')
        _obs.gauge('screen.action.last_ms', elapsed_ms)
        _obs.emit('screen.action', '%s %s' % (action, 'ok' if ok else 'error: %s' % detail.get('error', '')),
                  level='info' if ok else 'warning', action=action, backend=backend or 'input',
                  elapsed_ms=elapsed_ms)
        self.journal_append({'action': action, 'result': 'ok' if ok else 'error',
                             'backend': backend or 'input', 'point': list(point) if point else None,
                             'critical': critical, 'elapsed_ms': elapsed_ms})
        out = {'success': ok, 'action': action, 'backend': backend or 'input',
               'point': list(point) if point else None,
               'gate': gate_result, 'elapsed_ms': elapsed_ms}
        if not ok:
            out['code'] = 'action_failed'
            out['error'] = detail.get('error')
        if 'text' in detail:
            out['clipboard_chars'] = len(detail['text'])
        return out

    def execute_batch(self, steps):
        """Batch-цепочка (capability screen.batch, WRITE/confirm): fail-fast, abort между шагами."""
        if not isinstance(steps, list) or not (1 <= len(steps) <= MAX_BATCH_STEPS):
            return {'success': False, 'code': 'invalid_params',
                    'error': 'steps required (array 1..%d)' % MAX_BATCH_STEPS}
        results = []
        for i, step in enumerate(steps):
            if self._abort.is_set():
                results.append({'index': i, 'success': False, 'code': 'aborted'})
                break
            if not isinstance(step, dict):
                results.append({'index': i, 'success': False, 'code': 'invalid_params',
                                'error': 'step must be an object'})
                break
            r = dict(self.execute(step.get('action'), step.get('params') or {}))
            r['index'] = i
            results.append(r)
            if not r.get('success'):
                break
        completed = sum(1 for r in results if r.get('success'))
        ok = completed == len(steps) and len(results) == len(steps)
        _obs.inc('screen.batch', result='ok' if ok else 'error')
        return {'success': ok, 'completed': completed, 'total': len(steps), 'steps': results}

    # --- gateway registration --------------------------------------------------

    def register_capabilities(self, gateway):
        """Регистрация capabilities screen.* в Capability Gateway (R-018, runtime, idempotent)."""
        from agent_engine import AgentCapability
        existing = {c.get('id') for c in gateway.list_capabilities()}
        registered = []
        for name, spec in ACTION_SPECS.items():
            cid = 'screen.' + name
            if cid in existing:
                registered.append(cid)
                continue
            if name == 'batch':
                handler = lambda params: self.execute_batch(params.get('steps') or [])
            else:
                handler = lambda params, _a=name: self.execute(_a, params)
            gateway.register(AgentCapability(
                cid, spec['permission'], handler,
                schema=capability_schema(name),
                description=spec['description'], source='builtin:screen-auto'))
            registered.append(cid)
        return sorted(registered)


_AUTO = None
_LOCK = threading.Lock()


def get_automation():
    global _AUTO
    with _LOCK:
        if _AUTO is None:
            _AUTO = OSAutomation()
        return _AUTO


def reset_automation():
    global _AUTO
    with _LOCK:
        _AUTO = None
