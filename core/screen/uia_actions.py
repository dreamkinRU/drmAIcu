# -*- coding: utf-8 -*-
"""core.screen.uia_actions — lane22 SCREEN-UIA2 (issue #147): R-087 / SCR-03 (UIA-02) — UIA-first действия экрана.

Резолв цели UIA-first: vision-index (core/screen/index.py, R-086: label/text элемента → needle) → UIA element
(comtypes UIAutomationClient, Windows; match по Name/AutomationId) → UIA pattern (Invoke/Value) без координатного ввода;
vision-fallback, если UIA недоступен / элемент не найден / приложение без UIA (vision-index bbox_abs → koordinаты через input backend).
Действия: click / double_click / type / hotkey. Все действия — через Capability Gateway (R-018): permission screen.write →
WRITE/confirm (single-use token); params.autonomous → autonomous_disabled. dry-run (params.dry_run) — план без ввода.
Rate limit: min_interval_sec (throttle) + max_per_minute (скользящее окно 60 с). Abort — fail-safe флаг.

Безопасность: эвристика password-поля (Name/AutomationId/ClassName: password|passwd|pwd|pin|secret) — type в такое поле
требует params.allow_password_field=true; системные диалоги (class #32770 / системные процессы) — block, если не
params.allow_system_dialog=true. Вводимый текст НИКОГДА не пишется в журнал/OBS (только длина), redaction SEC-02.

Модуль stdlib-only на import; comtypes/pyautogui/psutil — lazy import. В тестах — fake client/input/indexer (без Windows/экрана).

lane55 SCREEN-STAB (issue #204, R-176): + action types select / expand / scroll (UIA patterns
SelectionItem/Toggle, ExpandCollapse, Scroll) + hotkey combos; resolve vision-index -> UIA
с bbox-refinement (uia_audit.pick_best_candidate по bbox_abs); метрика screen.uia_first_share;
guardrails в пайплайн действия (fail-closed, если policy-файл существует: unknown -> block).
"""
import re
import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone

from core import obs as _obs
from core import screen as _screen
from core.screen import automation as _automation
from core.screen import gate as _gate
from core.screen import guardrails as _guardrails
from core.screen import index as _index
from core.screen import uia_audit as _uia_audit

# UIA pattern IDs (UIAutomationClient.h) — числовые константы, чтобы не тянуть comtypes на import.
UIA_PATTERN_INVOKE = 10000
UIA_PATTERN_VALUE = 10002
UIA_PATTERN_SCROLL = 10004
UIA_PATTERN_EXPAND_COLLAPSE = 10005
UIA_PATTERN_SELECTION_ITEM = 10010
UIA_PATTERN_TOGGLE = 10015

# UIA ScrollAmount (UIAutomationClient.h)
UIA_SCROLL_LARGE_INCREMENT = 0
UIA_SCROLL_LARGE_DECREMENT = 1

TREE_SCOPE_CHILDREN = 2

PASSWORD_FIELD_RE = re.compile(r'(?i)(password|passwd|passphrase|pwd|\bpin\b|secret)')
SYSTEM_DIALOG_CLASSES = frozenset({'#32770'})
SYSTEM_DIALOG_PROCESSES = frozenset({
    'consent.exe', 'sihost.exe', 'csrss.exe', 'winlogon.exe', 'lockapp.exe', 'explorer.exe',
    'shellexperiencehost.exe', 'startmenuexperiencehost.exe', 'textinputhost.exe', 'searchhost.exe',
})

DEFAULT_LIMITS = {
    'max_depth': 8,
    'max_nodes': 600,
    'match_min_score': 0.5,
    'min_interval_sec': 0.25,
    'max_per_minute': 30,
    'max_text_len': _automation.MAX_TEXT_LEN,
    'max_keys': 4,
    'max_scroll_amount': 100,
    'index_refresh': True,
}

UIA_ACTION_SPECS = {
    'click':        {'permission': 'screen.write', 'point': True, 'pattern': 'Invoke', 'double': False,
                     'description': 'UIA-first клик по элементу (vision-index → UIA Invoke, иначе koordinаты); vision-fallback'},
    'double_click': {'permission': 'screen.write', 'point': True, 'pattern': 'Invoke', 'double': True,
                     'description': 'UIA-first двойной клик по элементу (vision-fallback)'},
    'type':         {'permission': 'screen.write', 'text': True, 'pattern': 'Value', 'double': False,
                     'description': 'UIA-first ввод текста в элемент (Value pattern → SetValue, иначе focus + typewrite); password-поле → allow_password_field'},
    'hotkey':       {'permission': 'screen.write', 'keys': True, 'pattern': None, 'double': False,
                     'description': 'Горячая клавиша (keys из allowlist, input backend)'},
    # lane55 R-176 (issue #204): + action types select / expand / scroll
    'select':       {'permission': 'screen.write', 'point': True, 'patterns': ('SelectionItem', 'Toggle', 'Invoke'),
                     'description': 'UIA-first выбор элемента списка/комбо/вкладки (SelectionItem.Select → Toggle → Invoke; иначе клик по координатам)'},
    'expand':       {'permission': 'screen.write', 'point': True, 'pattern': 'ExpandCollapse',
                     'description': 'UIA-first раскрытие/сворачивание узла (ExpandCollapse pattern; params.collapse=true → Collapse; иначе клик по координатам)'},
    'scroll':       {'permission': 'screen.write', 'point': True, 'point_optional': True, 'scroll': True, 'pattern': 'Scroll',
                     'description': 'UIA-first скролл (Scroll pattern; опц. target/x/y — позиция курсора; иначе input backend по amount)'},
}


def _ts():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _try_import(name):
    try:
        __import__(name)
        return True
    except Exception:
        return False


def capability_schema(action):
    """JSON Schema params для capability screen.uia.<action> (валидируется Capability Gateway, R-018)."""
    spec = UIA_ACTION_SPECS.get(action)
    if spec is None:
        return {'type': 'object', 'properties': {}}
    props = {
        'target': {'type': 'string'},
        'x': {'type': 'number', 'minimum': 0},
        'y': {'type': 'number', 'minimum': 0},
        'button': {'type': 'string', 'enum': ['left', 'right', 'middle']},
        'monitor': {'type': 'number', 'minimum': 0, 'maximum': 7},
        'autonomous': {'type': 'boolean'},
        'dry_run': {'type': 'boolean'},
        'allow_password_field': {'type': 'boolean'},
        'allow_system_dialog': {'type': 'boolean'},
    }
    if spec.get('text'):
        props['text'] = {'type': 'string'}
        props['interval'] = {'type': 'number', 'minimum': 0, 'maximum': 0.5}
    if spec.get('keys'):
        props['keys'] = {'type': 'array', 'minItems': 1, 'maxItems': DEFAULT_LIMITS['max_keys'],
                         'items': {'type': 'string'}}
    if spec.get('scroll'):
        lim = int(DEFAULT_LIMITS['max_scroll_amount'])
        props['amount'] = {'type': 'number', 'minimum': -lim, 'maximum': lim}
    if action == 'expand':
        props['collapse'] = {'type': 'boolean'}
    return {'type': 'object', 'properties': props}


def validate_uia_params(action, params, width=None, height=None, limits=None):
    """Кастомная валидация поверх gateway schema. -> список ошибок (пустой = ок)."""
    limits = dict(DEFAULT_LIMITS, **(limits or {}))
    spec = UIA_ACTION_SPECS.get(action)
    if spec is None:
        return ['unknown action: %r' % (action,)]
    params = params if isinstance(params, dict) else {}
    errors = []
    if params.get('autonomous'):
        errors.append('autonomous mode is disabled (no autonomous execution)')
    has_xy = params.get('x') is not None and params.get('y') is not None
    target = str(params.get('target') or '').strip()
    if spec.get('point') and not spec.get('point_optional') and not has_xy and not target:
        errors.append('point action requires x/y or target')
    if spec.get('text') and not target and not has_xy:
        pass  # type без target — ввод в текущий focus (разрешено)
    if has_xy:
        try:
            x, y = float(params.get('x')), float(params.get('y'))
        except (TypeError, ValueError):
            errors.append('x/y must be numbers')
        else:
            if width and height and not (0 <= x < float(width) and 0 <= y < float(height)):
                errors.append('x/y out of screen bounds (%s x %s)' % (width, height))
    if spec.get('text'):
        text = params.get('text')
        if not isinstance(text, str) or not text:
            errors.append('text required (string)')
        elif len(text) > int(limits.get('max_text_len', DEFAULT_LIMITS['max_text_len'])):
            errors.append('text too long (%d > %d)' % (len(text), limits['max_text_len']))
    if spec.get('keys'):
        keys = params.get('keys')
        if not isinstance(keys, list) or not (1 <= len(keys) <= int(limits.get('max_keys', 4))):
            errors.append('keys required (array 1..%d)' % limits.get('max_keys', 4))
        else:
            for k in keys:
                if str(k).lower() not in _automation.KEYS:
                    errors.append('key not in allowlist: %r' % (k,))
    if spec.get('scroll'):
        amount = params.get('amount')
        lim = float(limits.get('max_scroll_amount', 100))
        if isinstance(amount, bool) or not isinstance(amount, (int, float)):
            errors.append('amount required (number -%d..%d)' % (lim, lim))
        elif not (-lim <= float(amount) <= lim):
            errors.append('amount out of range (-%d..%d)' % (lim, lim))
    if action == 'expand' and 'collapse' in params and not isinstance(params['collapse'], bool):
        errors.append('collapse must be bool')
    return errors


def is_password_field(info):
    """Эвристика password-поля по Name/AutomationId/ClassName UIA-элемента (R-087 safety)."""
    info = info or {}
    hay = ' '.join([str(info.get('name') or ''), str(info.get('automation_id') or ''),
                    str(info.get('class_name') or '')])
    return bool(PASSWORD_FIELD_RE.search(hay))


def is_system_dialog(info, process=''):
    """Эвристика системного диалога: class #32770 или системный процесс (R-087 safety)."""
    info = info or {}
    if str(info.get('class_name') or '') in SYSTEM_DIALOG_CLASSES:
        return True
    return str(process or '').lower() in SYSTEM_DIALOG_PROCESSES


def _process_name(pid):
    if not pid:
        return ''
    try:
        import psutil
        return psutil.Process(int(pid)).name()
    except Exception:
        return ''


def _score_info(info, needle):
    """Скор совпадения UIA-элемента с needle (normalize; точное = 1.0, вхождение = 0.8) по Name/AutomationId."""
    if not needle:
        return 0.0
    best = 0.0
    for field in ('name', 'automation_id'):
        cand = _gate.normalize(info.get(field))
        if not cand:
            continue
        if cand == needle:
            best = max(best, 1.0)
        elif needle in cand or cand in needle:
            best = max(best, 0.8)
    return best


def _rect_center(info):
    rect = (info or {}).get('rect')
    if not isinstance(rect, dict):
        return None
    try:
        return [int(round((float(rect['left']) + float(rect['right'])) / 2)),
                int(round((float(rect['top']) + float(rect['bottom'])) / 2))]
    except (KeyError, TypeError, ValueError):
        return None


def _public_element(info, score=None, process=''):
    """Публичное (безопасное для ответа) описание UIA-элемента."""
    info = info or {}
    out = {
        'name': str(info.get('name') or '')[:200],
        'automation_id': str(info.get('automation_id') or '')[:200],
        'class_name': str(info.get('class_name') or '')[:120],
        'control_type': info.get('control_type'),
        'rect': info.get('rect'),
        'process': process or '',
    }
    if score is not None:
        out['score'] = round(float(score), 3)
    return out


def public_resolution(res):
    """Resolution без внутренних полей (raw el) — для REST/UI."""
    if not isinstance(res, dict):
        return res
    return {k: v for k, v in res.items() if k != 'el'}


class UIAActionClient:
    """UIA-first поиск элемента: BFS по дереву (read-only) + patterns Invoke/Value + rect. client — comtypes или fake."""

    def __init__(self, client, max_depth=8, max_nodes=600):
        self._client = client
        self._max_depth = int(max_depth)
        self._max_nodes = int(max_nodes)

    def find(self, needles):
        """
        -> {'el', 'info', 'score'} лучшего совпадения по любому needle (score >= 1 pass) | None.
        BFS с лимитами; чтение только (Current* / FindAll), без Invoke на этом этапе.
        """
        needles = [_gate.normalize(n) for n in (needles or []) if _gate.normalize(n)]
        if not needles:
            return None
        root = self._client.GetRootElement()
        queue = [(root, 0)]
        visited = 0
        best = None
        while queue and visited < self._max_nodes:
            el, depth = queue.pop(0)
            visited += 1
            info = _automation.UIABackend._el_info(el, depth)
            score = 0.0
            for n in needles:
                score = max(score, _score_info(info, n))
            if best is None or score > best['score']:
                best = {'el': el, 'info': info, 'score': score}
            if score >= 1.0:
                break
            if depth < self._max_depth:
                try:
                    for child in el.FindAll(TREE_SCOPE_CHILDREN, self._client.CreateTrueCondition()):
                        queue.append((child, depth + 1))
                except Exception:
                    pass
        return best

    @staticmethod
    def _pattern(el, pattern_id):
        try:
            return el.GetCurrentPattern(pattern_id)
        except Exception:
            return None

    def invoke(self, el):
        """UIA Invoke pattern (без координатного ввода). -> bool."""
        p = self._pattern(el, UIA_PATTERN_INVOKE)
        if p is None:
            return False
        try:
            p.Invoke()
            return True
        except Exception:
            return False

    def set_value(self, el, text):
        """UIA Value pattern SetValue (текст не проходит через буфер обмена). -> bool."""
        p = self._pattern(el, UIA_PATTERN_VALUE)
        if p is None:
            return False
        try:
            p.SetValue(text)
            return True
        except Exception:
            return False

    @staticmethod
    def set_focus(el):
        try:
            el.SetFocus()
            return True
        except Exception:
            return False

    def find_candidates(self, needles):
        """
        R-176: все кандидаты BFS (score > 0), отсортированные по score desc:
        [{'el', 'info', 'score'}]. Для bbox-refinement (uia_audit.pick_best_candidate).
        """
        needles = [_gate.normalize(n) for n in (needles or []) if _gate.normalize(n)]
        if not needles:
            return []
        root = self._client.GetRootElement()
        queue = [(root, 0)]
        visited = 0
        out = []
        while queue and visited < self._max_nodes:
            el, depth = queue.pop(0)
            visited += 1
            info = _automation.UIABackend._el_info(el, depth)
            score = 0.0
            for n in needles:
                score = max(score, _score_info(info, n))
            if score > 0:
                out.append({'el': el, 'info': info, 'score': score})
            if depth < self._max_depth:
                try:
                    for child in el.FindAll(TREE_SCOPE_CHILDREN, self._client.CreateTrueCondition()):
                        queue.append((child, depth + 1))
                except Exception:
                    pass
        out.sort(key=lambda c: c['score'], reverse=True)
        return out

    def select(self, el):
        """
        R-176 UIA Select: SelectionItem.Select() -> Toggle.Toggle() -> Invoke(). -> 'select'|'toggle'|'invoke' | None."""
        for pid, kind in ((UIA_PATTERN_SELECTION_ITEM, 'select'), (UIA_PATTERN_TOGGLE, 'toggle'),
                          (UIA_PATTERN_INVOKE, 'invoke')):
            p = self._pattern(el, pid)
            if p is None:
                continue
            try:
                if kind == 'select':
                    p.Select()
                elif kind == 'toggle':
                    p.Toggle()
                else:
                    p.Invoke()
                return kind
            except Exception:
                continue
        return None

    def expand(self, el, collapse=False):
        """R-176 UIA ExpandCollapse: Expand() | Collapse(). -> bool."""
        p = self._pattern(el, UIA_PATTERN_EXPAND_COLLAPSE)
        if p is None:
            return False
        try:
            if collapse:
                p.Collapse()
            else:
                p.Expand()
            return True
        except Exception:
            return False

    def scroll(self, el, amount):
        """
        R-176 UIA Scroll pattern: Scroll(0, LargeIncrement|LargeDecrement) по знаку amount;
        fallback SetScrollPercent(-1, 0|100). -> bool."""
        p = self._pattern(el, UIA_PATTERN_SCROLL)
        if p is None:
            return False
        try:
            a = int(amount)
        except (TypeError, ValueError):
            return False
        if a == 0:
            return False
        vertical = UIA_SCROLL_LARGE_INCREMENT if a > 0 else UIA_SCROLL_LARGE_DECREMENT
        try:
            p.Scroll(0, vertical)
            return True
        except Exception:
            pass
        try:
            p.SetScrollPercent(-1, 100 if a > 0 else 0)
            return True
        except Exception:
            return False


class UIAActions:
    """
    UIA-first действия (R-087 / UIA-02). Резолв: coords → UIA (vision-index needles → element → Invoke/Value) →
    vision-index bbox_abs (fallback; пустой индекс может быть обновлён через capture+vision).
    Все mutating вызовы — через capabilities screen.uia.* (register_capabilities, WRITE/confirm).
    """

    def __init__(self, input_backend=None, uia_client=None, indexer=None, capture_fn=None, vision_fn=None,
                 base_dir=None, config=None, now_fn=None):
        self._input_backend = input_backend
        self._uia_raw = uia_client
        self._indexer = indexer
        self._capture_fn = capture_fn
        self._vision_fn = vision_fn
        self._base_dir = base_dir
        self._cfg = dict(DEFAULT_LIMITS, **(config or {}))
        self._now = now_fn or time.monotonic
        self._lock = threading.RLock()
        self._abort = threading.Event()
        self._last_ts = 0.0
        self._recent = deque()
        self._input_failed = False
        self._uia_failed = False

    # --- lazy backends -------------------------------------------------------

    def _input(self):
        if self._input_backend is not None:
            return self._input_backend
        if self._input_failed:
            return None
        try:
            self._input_backend = _automation.PyAutoGUIInput()
        except Exception:
            self._input_failed = True
            return None
        return self._input_backend

    def _uia(self):
        """UIAActionClient | None (не Windows / нет comtypes / клиент не задан и не создался)."""
        if self._uia_raw is not None:
            return UIAActionClient(self._uia_raw, max_depth=int(self._cfg['max_depth']),
                                   max_nodes=int(self._cfg['max_nodes']))
        if self._uia_failed or sys.platform != 'win32':
            return None
        try:
            import comtypes.client
            self._uia_raw = comtypes.client.CreateObject('UIAutomationClient')
        except Exception:
            self._uia_failed = True
            return None
        return UIAActionClient(self._uia_raw, max_depth=int(self._cfg['max_depth']),
                               max_nodes=int(self._cfg['max_nodes']))

    def _indexer_obj(self):
        if self._indexer is not None:
            return self._indexer
        return _index.get_indexer()

    def _screen_size(self, monitor=0):
        cap = self._capture_fn
        if cap is None:
            try:
                cap = _gate._default_capture()
            except Exception:
                cap = None
        if cap is not None:
            try:
                shot = cap(monitor=monitor)
                return shot.get('width'), shot.get('height')
            except Exception:
                pass
        inp = self._input()
        if inp is not None:
            try:
                w, h = inp.size()
                return int(w), int(h)
            except Exception:
                pass
        return None, None

    # --- info / status -------------------------------------------------------

    def backend_info(self):
        uia_ok = sys.platform == 'win32' and _try_import('comtypes')
        return {
            'uia_comtypes': {'available': uia_ok},
            'pyautogui': {'available': _try_import('pyautogui')},
            'input': {'available': self._input() is not None},
            'index': {'available': self._indexer_obj().latest() is not None},
        }

    def rate_status(self):
        now = self._now()
        with self._lock:
            recent = sum(1 for t in self._recent if now - t < 60.0)
        return {'max_per_minute': int(self._cfg['max_per_minute']),
                'recent': recent,
                'min_interval_sec': float(self._cfg['min_interval_sec'])}

    def status(self):
        idx = self._indexer_obj()
        return {
            'actions': [{'id': 'screen.uia.' + name, 'permission': spec['permission'], 'level': 'write',
                         'policy': 'confirm', 'schema': capability_schema(name),
                         'description': spec['description'], 'source': 'builtin:screen-uia2'}
                        for name, spec in UIA_ACTION_SPECS.items()],
            'backends': self.backend_info(),
            'index_available': idx.latest() is not None,
            'limits': {k: v for k, v in self._cfg.items()},
            'rate': self.rate_status(),
            'abort_set': self._abort.is_set(),
            'autonomous': False,
            'uia_first_share': uia_first_share(),
        }

    # --- abort / rate limit --------------------------------------------------

    def abort(self):
        self._abort.set()
        return True

    def clear_abort(self):
        self._abort.clear()

    def _rate_limit(self):
        """Throttle (min_interval) + скользящее окно max_per_minute. -> None (ок, записано) | 'rate_limited'."""
        min_interval = float(self._cfg['min_interval_sec'])
        max_per_minute = int(self._cfg['max_per_minute'])
        with self._lock:
            now = self._now()
            wait = min_interval - (now - self._last_ts)
            if wait > 0:
                time.sleep(wait)
                now = self._now()
            self._last_ts = now
            self._recent = deque(t for t in self._recent if now - t < 60.0)
            if len(self._recent) >= max_per_minute:
                return 'rate_limited'
            self._recent.append(now)
            return None

    # --- resolution (UIA-first → vision-fallback) -----------------------------

    def resolve(self, target=None, x=None, y=None, monitor=0):
        """
        Резолв цели: x/y → coords; иначе vision-index query → needles → UIA-first find → vision-fallback (bbox_abs).
        Пустой индекс может быть обновлён (capture+vision, если limits.index_refresh).
        -> {'backend': 'coords'|'uia'|'index'|'vision'|None, 'point', 'element', 'match', 'needles', 'score', 'code'?}.
        """
        if x is not None and y is not None:
            try:
                return {'backend': 'coords', 'point': [int(x), int(y)], 'target': target or None,
                        'needles': [], 'score': 1.0}
            except (TypeError, ValueError):
                return {'backend': None, 'code': 'invalid_coords', 'target': target or None}
        target = str(target or '').strip()
        if not target:
            return {'backend': None, 'code': 'target_required'}
        needles = [target]
        match = None
        refreshed = False
        idx = None
        try:
            idx = self._indexer_obj()
        except Exception:
            idx = None
        if idx is not None:
            try:
                q = idx.query(target, limit=5)
                match = self._first_point_match(q.get('matches'))
                if match is None and bool(self._cfg.get('index_refresh')) and idx.latest() is None:
                    r = idx.refresh(monitor=monitor, capture_fn=self._capture_fn, vision_fn=self._vision_fn)
                    refreshed = bool(r.get('success'))
                    if refreshed:
                        q = idx.query(target, limit=5)
                        match = self._first_point_match(q.get('matches'))
                if match is not None:
                    for n in _index.uia_needles(match):
                        if _gate.normalize(n) not in [_gate.normalize(x) for x in needles]:
                            needles.append(n)
            except Exception:
                match = None
        uia = self._uia()
        if uia is not None:
            try:
                if match is not None and match.get('bbox_abs'):
                    # R-176: vision-index bbox_abs -> bbox-refinement среди UIA-кандидатов
                    found = _uia_audit.pick_best_candidate(
                        uia.find_candidates(needles), match.get('bbox_abs'),
                        min_score=float(self._cfg['match_min_score']))
                else:
                    found = uia.find(needles)
            except Exception:
                found = None
            if found is not None and found['score'] >= float(self._cfg['match_min_score']):
                point = _rect_center(found['info'])
                proc = _process_name(found['info'].get('process_id'))
                if point is not None:
                    return {'backend': 'uia', 'point': point, 'target': target, 'needles': needles,
                            'score': round(found['score'], 3), 'el': found['el'],
                            'element': _public_element(found['info'], found['score'], proc),
                            'index_match': match, 'uia_available': True}
                # элемент найден, но offscreen (rect None) → vision-fallback по индексу
        if match is not None and match.get('bbox_abs'):
            bbox = match['bbox_abs']
            try:
                point = [int(round((float(bbox[0]) + float(bbox[2])) / 2)),
                         int(round((float(bbox[1]) + float(bbox[3])) / 2))]
            except (TypeError, ValueError, IndexError):
                point = None
            if point is not None:
                return {'backend': 'vision' if refreshed else 'index', 'point': point, 'target': target,
                        'needles': needles, 'match': match, 'uia_available': uia is not None}
        return {'backend': None, 'code': 'target_not_resolved', 'target': target, 'needles': needles,
                'uia_available': uia is not None, 'index_match': match}

    @staticmethod
    def _first_point_match(matches):
        for m in matches or []:
            if isinstance(m, dict) and m.get('kind') == 'element' and m.get('bbox_abs'):
                return m
        return None

    # --- execution -----------------------------------------------------------

    def _plan(self, action, params, resolved):
        spec = UIA_ACTION_SPECS[action]
        plan = {
            'action': action,
            'target': resolved.get('target') if resolved else (params.get('target') or None),
            'backend': resolved.get('backend') if resolved else 'input',
            'point': resolved.get('point') if resolved else None,
            'element': resolved.get('element') if resolved else None,
            'pattern': spec.get('pattern') if (resolved and resolved.get('backend') == 'uia') else None,
            'uia_available': resolved.get('uia_available') if resolved else (self._uia() is not None),
        }
        if spec.get('text'):
            plan['text_chars'] = len(str(params.get('text') or ''))
            info = (resolved or {}).get('element') or {}
            plan['password_field'] = is_password_field(info)
        if spec.get('keys'):
            plan['keys'] = [str(k).lower() for k in (params.get('keys') or [])]
        if spec.get('patterns') and resolved and resolved.get('backend') == 'uia':
            plan['patterns'] = list(spec['patterns'])
        if spec.get('scroll'):
            plan['amount'] = params.get('amount')
        if action == 'expand':
            plan['collapse'] = bool(params.get('collapse'))
        return plan

    def execute(self, action, params=None):
        """
        Одно UIA-first действие (handler capability screen.uia.<action>). Без confirmation — решает gateway.
        -> {'success', 'action', 'backend', 'point', 'dry_run', 'plan'?, 'elapsed_ms'} | {'success': False, 'code'}.
        """
        params = params if isinstance(params, dict) else {}
        t0 = time.perf_counter()
        action = str(action or '').strip().lower()
        spec = UIA_ACTION_SPECS.get(action)
        if spec is None:
            return {'success': False, 'code': 'unknown_action', 'error': 'unknown action: %r' % (action,)}
        if params.get('autonomous'):
            _obs.inc('screen.uia.action', action=action, result='rejected')
            return {'success': False, 'code': 'autonomous_disabled',
                    'error': 'autonomous mode is disabled: every screen action requires explicit confirmation'}
        if self._abort.is_set():
            return {'success': False, 'code': 'aborted', 'error': 'abort flag set (fail-safe)'}
        monitor = params.get('monitor') or 0
        width, height = self._screen_size(monitor)
        errors = validate_uia_params(action, params, width, height, self._cfg)
        if errors:
            _obs.inc('screen.uia.action', action=action, result='invalid')
            return {'success': False, 'code': 'invalid_params', 'errors': errors, 'error': '; '.join(errors)}
        rate = self._rate_limit()
        if rate is not None:
            _obs.inc('screen.uia.action', action=action, result='rate_limited')
            return {'success': False, 'code': 'rate_limited',
                    'error': 'rate limit: max %d actions per minute' % int(self._cfg['max_per_minute']),
                    'rate': self.rate_status()}

        target = str(params.get('target') or '').strip() or None
        has_xy = params.get('x') is not None and params.get('y') is not None
        resolved = None
        if (spec.get('point') and (target or has_xy)) or (spec.get('text') and target):
            resolved = self.resolve(target=target, x=params.get('x'), y=params.get('y'), monitor=monitor)
            if resolved.get('backend') is None:
                _obs.inc('screen.uia.action', action=action, result='error')
                _obs.inc('screen.uia.resolve', backend='none')
                return {'success': False, 'code': resolved.get('code') or 'target_not_resolved',
                        'error': 'cannot resolve target: %r (UIA unavailable=%s, index match=%s)'
                                 % (target, not resolved.get('uia_available'), resolved.get('index_match') is not None),
                        'resolution': public_resolution(resolved)}
            _obs.inc('screen.uia.resolve', backend=resolved.get('backend'))
            share = uia_first_share()
            if share is not None:
                _obs.gauge('screen.uia_first_share', share)

        # safety heuristics
        info = (resolved or {}).get('element') or {}
        proc = info.get('process') or ''
        if resolved and is_system_dialog(info, proc) and not params.get('allow_system_dialog'):
            _obs.inc('screen.uia.action', action=action, result='blocked')
            return {'success': False, 'code': 'system_dialog_blocked',
                    'error': 'target is a system dialog (class #32770 / system process) — set allow_system_dialog=true to override',
                    'resolution': public_resolution(resolved)}
        if action == 'type' and resolved and is_password_field(info) and not params.get('allow_password_field'):
            _obs.inc('screen.uia.action', action=action, result='blocked')
            return {'success': False, 'code': 'password_field_blocked',
                    'error': 'target looks like a password field — set allow_password_field=true to override (still requires confirmation)',
                    'resolution': public_resolution(resolved)}

        # R-176: guardrails в пайплайн действия — fail-closed, если policy-файл существует
        # (state != MISSING; corrupt/unknown schema -> дефолты unknown='block'). Violation ->
        # OBS screen.guardrails.violation + journal (внутри guardrails.check_action) + block.
        try:
            _pol, gstate, _gerr = _guardrails.load_policy_state(self._base_dir)
        except Exception:
            gstate = 'MISSING'
        if gstate and gstate != 'MISSING':
            ctx = {'element': info}
            if proc:
                ctx['process'] = proc
            verdict = _guardrails.check_action(action, params, context=ctx, base_dir=self._base_dir)
            if not verdict.get('allowed'):
                _obs.inc('screen.uia.action', action=action, result='blocked')
                self._journal(action, 'blocked', None, resolved, params, t0)
                return {'success': False, 'code': 'guardrails_blocked',
                        'reasons': verdict.get('reasons') or [],
                        'error': 'guardrails blocked: %s' % ', '.join(verdict.get('reasons') or []),
                        'resolution': public_resolution(resolved)}

        dry_run = bool(params.get('dry_run'))
        plan = self._plan(action, params, resolved)
        if dry_run:
            _obs.inc('screen.uia.action', action=action, result='dry_run')
            self._journal(action, 'dry_run', plan, resolved, params, t0)
            return {'success': True, 'action': action, 'dry_run': True, 'plan': plan,
                    'backend': plan.get('backend'), 'point': plan.get('point'),
                    'elapsed_ms': round((time.perf_counter() - t0) * 1000, 1)}

        performed = self._perform(action, params, resolved)
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        ok = bool(performed.get('success'))
        backend = performed.get('backend') or (resolved or {}).get('backend') or 'input'
        _obs.inc('screen.uia.action', action=action, result='ok' if ok else 'error', backend=backend)
        _obs.gauge('screen.uia.last_ms', elapsed_ms)
        _obs.emit('screen.uia.action', '%s %s via %s' % (action, 'ok' if ok else 'error', backend),
                  level='info' if ok else 'warning', action=action, backend=backend, dry_run=False)
        self._journal(action, 'ok' if ok else 'error', plan, resolved, params, t0, performed)
        out = {'success': ok, 'action': action, 'backend': backend, 'dry_run': False,
               'point': (resolved or {}).get('point'), 'target': target,
               'resolution': public_resolution(resolved), 'elapsed_ms': elapsed_ms}
        if not ok:
            out['code'] = 'action_failed'
            out['error'] = performed.get('error')
        return out

    def _perform(self, action, params, resolved):
        """Фактический ввод. UIA-first: Invoke/Value pattern; иначе koordinаты через input backend."""
        inp = self._input()
        if inp is None:
            return {'success': False, 'error': 'input backend unavailable (pyautogui not installed)'}
        resolved = resolved or {}
        backend = resolved.get('backend')
        point = resolved.get('point')
        try:
            if action in ('click', 'double_click'):
                el = resolved.get('el')
                if backend == 'uia' and el is not None:
                    uia = self._uia()
                    if uia is not None and uia.invoke(el):
                        return {'success': True, 'backend': 'uia-invoke'}
                    if point is not None:
                        if action == 'click':
                            inp.click(point[0], point[1], button=params.get('button') or 'left')
                        else:
                            inp.double_click(point[0], point[1], button=params.get('button') or 'left')
                        return {'success': True, 'backend': 'uia-coords'}
                    return {'success': False, 'error': 'uia element has no Invoke pattern and no rect'}
                if point is None:
                    return {'success': False, 'error': 'no point resolved'}
                if action == 'click':
                    inp.click(point[0], point[1], button=params.get('button') or 'left')
                else:
                    inp.double_click(point[0], point[1], button=params.get('button') or 'left')
                return {'success': True, 'backend': backend or 'coords'}
            if action == 'type':
                text = str(params.get('text') or '')
                el = resolved.get('el')
                if backend == 'uia' and el is not None:
                    uia = self._uia()
                    if uia is not None and uia.set_value(el, text):
                        return {'success': True, 'backend': 'uia-value'}
                    if uia is not None:
                        uia.set_focus(el)
                    if point is not None:
                        inp.click(point[0], point[1], button='left')
                    inp.typewrite(text, interval=float(params.get('interval') or 0.01))
                    return {'success': True, 'backend': 'uia-focus'}
                if point is not None:
                    inp.click(point[0], point[1], button='left')
                inp.typewrite(text, interval=float(params.get('interval') or 0.01))
                return {'success': True, 'backend': backend or 'input'}
            if action == 'hotkey':
                inp.hotkey([str(k).lower() for k in (params.get('keys') or [])])
                return {'success': True, 'backend': 'input'}
            if action == 'select':
                el = resolved.get('el')
                if backend == 'uia' and el is not None:
                    uia = self._uia()
                    if uia is not None:
                        how = uia.select(el)
                        if how:
                            return {'success': True, 'backend': 'uia-' + how}
                    if point is not None:
                        inp.click(point[0], point[1], button=params.get('button') or 'left')
                        return {'success': True, 'backend': 'uia-coords'}
                    return {'success': False, 'error': 'uia element has no Select/Toggle/Invoke pattern and no rect'}
                if point is None:
                    return {'success': False, 'error': 'no point resolved'}
                inp.click(point[0], point[1], button=params.get('button') or 'left')
                return {'success': True, 'backend': backend or 'coords'}
            if action == 'expand':
                el = resolved.get('el')
                collapse = bool(params.get('collapse'))
                if backend == 'uia' and el is not None:
                    uia = self._uia()
                    if uia is not None and uia.expand(el, collapse=collapse):
                        return {'success': True, 'backend': 'uia-expand'}
                    if point is not None:
                        inp.click(point[0], point[1], button=params.get('button') or 'left')
                        return {'success': True, 'backend': 'uia-coords'}
                    return {'success': False, 'error': 'uia element has no ExpandCollapse pattern and no rect'}
                if point is None:
                    return {'success': False, 'error': 'no point resolved'}
                inp.click(point[0], point[1], button=params.get('button') or 'left')
                return {'success': True, 'backend': backend or 'coords'}
            if action == 'scroll':
                try:
                    amount = int(params.get('amount') or 0)
                except (TypeError, ValueError):
                    return {'success': False, 'error': 'amount must be int'}
                el = resolved.get('el')
                if backend == 'uia' and el is not None:
                    uia = self._uia()
                    if uia is not None and uia.scroll(el, amount):
                        return {'success': True, 'backend': 'uia-scroll'}
                px = point[0] if point is not None else params.get('x')
                py = point[1] if point is not None else params.get('y')
                inp.scroll(amount, x=px, y=py)
                if point is not None:
                    return {'success': True, 'backend': 'uia-coords' if backend == 'uia' else backend}
                return {'success': True, 'backend': 'input'}
            return {'success': False, 'error': 'unknown action: %r' % (action,)}
        except Exception as e:
            return {'success': False, 'error': str(e)[:200]}

    def _journal(self, action, result, plan, resolved, params, t0, performed=None):
        """journal kind=uia_action (data/screen/journal.jsonl, redaction SEC-02). Текст ввода — только длина."""
        try:
            entry = {
                'kind': 'uia_action',
                'action': action,
                'result': result,
                'backend': (performed or {}).get('backend') or (plan or {}).get('backend'),
                'point': (resolved or {}).get('point') or (plan or {}).get('point'),
                'target': (resolved or {}).get('target') or params.get('target'),
                'text_chars': len(str(params.get('text') or '')) if UIA_ACTION_SPECS.get(action, {}).get('text') else None,
                'keys': [str(k).lower() for k in (params.get('keys') or [])] if UIA_ACTION_SPECS.get(action, {}).get('keys') else None,
                'dry_run': bool(params.get('dry_run')),
                'elapsed_ms': round((time.perf_counter() - t0) * 1000, 1),
            }
            _screen.journal_append(entry, base_dir=self._base_dir)
        except Exception:
            pass

    # --- gateway registration (R-018) ----------------------------------------

    def register_capabilities(self, gateway):
        """Регистрация capabilities screen.uia.* (idempotent) в Capability Gateway."""
        from agent_engine import AgentCapability
        existing = {c.get('id') for c in gateway.list_capabilities()}
        registered = []
        for name, spec in UIA_ACTION_SPECS.items():
            cid = 'screen.uia.' + name
            if cid in existing:
                registered.append(cid)
                continue
            gateway.register(AgentCapability(
                cid, spec['permission'], lambda params, _a=name: self.execute(_a, params),
                schema=capability_schema(name),
                description=spec['description'], source='builtin:screen-uia2'))
            registered.append(cid)
        return sorted(registered)


def uia_first_share(snap=None):
    """
    R-176: доля UIA-first резолюций среди target-based резолюций из OBS counters
    (screen.uia.resolve:backend=...): uia / (uia + index + vision). -> float 0..1 | None (нет данных)."""
    snap = snap if snap is not None else _obs.snapshot_metrics()
    counters = snap.get('counters') or {}

    def _c(backend):
        return int(counters.get('screen.uia.resolve:backend=' + backend, 0) or 0)

    uia = _c('uia')
    fallback = _c('index') + _c('vision')
    total = uia + fallback
    return round(uia / total, 4) if total else None


_ACTIONS = None
_LOCK = threading.Lock()


def get_actions():
    global _ACTIONS
    with _LOCK:
        if _ACTIONS is None:
            _ACTIONS = UIAActions()
        return _ACTIONS


def reset_actions():
    global _ACTIONS
    with _LOCK:
        _ACTIONS = None
