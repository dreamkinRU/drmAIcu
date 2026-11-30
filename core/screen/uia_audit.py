# -*- coding: utf-8 -*-
"""core.screen.uia_audit — lane18 SCREEN-UIA (issue #138): R-085 / SCR-01 — аудит UIA/pywinauto на Windows.

Задача аудита: какие приложения доступны через UI Automation (UIA), а какие — нет; матрица
«приложение → доступно» на реальной машине + рекомендации, где нужен vision-fallback
(capture + локальная VLM + match_element, core/screen/automation.py §3).

Read-only по отношению к ОС: ТОЛЬКО enumeration UIA-дерева (walk, никаких Invoke/SetValue/Select) —
никаких действий на экране, поэтому CRITICAL-gate (R-049) не требуется; mutating REST (запись отчёта
в локальный файл) — под origin-guard SEC-01 как /api/screen/fix-backends.

Отчёт: data/screen/uia_audit.json (машинно-генерируемый, .gitignore) + сводка в docs/SCREEN_AUTOMATION.md §9.
Модуль stdlib-only на import; comtypes/pywinauto/win32api/psutil — lazy import. В тестах — fake-клиент
(client_factory), без реальной машины.
"""
import os
import sys
import threading
import time
from datetime import datetime, timezone

from core import obs as _obs
from core import screen as _screen
from core.screen import automation as _automation
from core.screen import gate as _gate
from core.screen import guardrails as _guardrails

# UIA ControlType IDs (UIAutomationClient.h) — подмножество, остальное — str(int).
CONTROL_TYPE_NAMES = {
    50000: 'Button', 50001: 'Calendar', 50002: 'CheckBox', 50003: 'ComboBox', 50004: 'Edit',
    50005: 'Hyperlink', 50006: 'Image', 50007: 'ListItem', 50008: 'List', 50009: 'Menu',
    50010: 'MenuBar', 50011: 'MenuItem', 50012: 'ProgressBar', 50013: 'RadioButton',
    50014: 'ScrollBar', 50015: 'Slider', 50016: 'Spinner', 50017: 'StatusBar', 50018: 'Tab',
    50019: 'TabItem', 50020: 'Text', 50021: 'ToolBar', 50022: 'ToolTip', 50023: 'Tree',
    50024: 'TreeItem', 50025: 'Custom', 50026: 'DataGrid', 50027: 'DataItem', 50028: 'Document',
    50029: 'SplitButton', 50030: 'Window', 50031: 'Pane', 50032: 'Header', 50033: 'HeaderItem',
    50034: 'Table', 50035: 'TitleBar', 50036: 'Separator', 50037: 'SemanticZoom', 50038: 'AppBar',
    50039: 'Group', 50040: 'Thumb',
}

INTERACTIVE_CONTROL_TYPES = frozenset({
    'Button', 'Edit', 'ComboBox', 'CheckBox', 'RadioButton', 'Slider', 'Spinner', 'ListItem',
    'MenuItem', 'Hyperlink', 'TabItem', 'TreeItem', 'DataItem', 'SplitButton',
})


class UIAUnavailable(RuntimeError):
    """UIA недоступен на этой машине (не Windows / нет comtypes) и client_factory не задан."""


def _ts():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _try_import(name):
    try:
        __import__(name)
        return True
    except Exception:
        return False


def _base(base_dir=None):
    return base_dir or _screen.SCREEN_DIR


def _audit_path(base_dir=None):
    return os.path.join(_base(base_dir), 'uia_audit.json')


def probe_backends():
    """Какие UIA-пути доступа доступны на этой машине (lazy-probe, без подключения): comtypes/pywinauto/win32api."""
    win32 = sys.platform == 'win32'
    return {
        'platform': sys.platform,
        'comtypes': win32 and _try_import('comtypes'),
        'pywinauto': _try_import('pywinauto'),
        'win32api': win32 and _try_import('win32api'),
        'psutil': _try_import('psutil'),
    }


def _default_client_factory():
    """comtypes UIAutomationClient (только Windows); иначе UIAUnavailable."""
    if sys.platform != 'win32':
        raise UIAUnavailable('UIA доступен только на Windows (sys.platform=%s)' % sys.platform)
    try:
        import comtypes.client
        return comtypes.client.CreateObject('UIAutomationClient')
    except Exception as e:
        raise UIAUnavailable('comtypes UIAutomationClient недоступен: %s' % str(e)[:200])


def _process_name(pid):
    if not pid:
        return ''
    try:
        import psutil
        return psutil.Process(int(pid)).name()
    except Exception:
        pass
    if sys.platform == 'win32':
        try:
            import win32api
            import win32process
            handle = win32api.OpenProcess(0x0410, False, int(pid))
            try:
                return os.path.basename(win32process.GetModuleFileNameEx(handle, 0))
            finally:
                win32api.CloseHandle(handle)
        except Exception:
            pass
    return 'pid:%s' % pid


def _control_type_name(control_type):
    if control_type is None:
        return ''
    return CONTROL_TYPE_NAMES.get(int(control_type), str(int(control_type)))


def list_top_windows(uia, max_apps=12):
    """Верхнеуровневые окна (дети root): [{'title','class_name','process','pid','control_type','rect'}]."""
    TREE_SCOPE_CHILDREN = 2
    out = []
    try:
        root = uia._client.GetRootElement()
        children = root.FindAll(TREE_SCOPE_CHILDREN, uia._client.CreateTrueCondition())
    except Exception as e:
        raise UIAUnavailable('не удалось перечислить окна (GetRootElement/FindAll): %s' % str(e)[:200])
    for el in list(children)[:max(1, int(max_apps))]:
        info = uia._el_info(el, 1)
        pid = info.get('process_id')
        out.append({
            'title': info.get('name', ''),
            'class_name': info.get('class_name', ''),
            'process': _process_name(pid),
            'pid': pid,
            'control_type': _control_type_name(info.get('control_type')),
            'rect': info.get('rect'),
        })
    return out


def audit_app(window, uia, max_depth=6, max_nodes=400, interactive_min=1, sample_max=8):
    """Аудит одного окна: обход поддерева (read-only) → матрица-строка «приложение → доступно»."""
    row = {'process': window.get('process', ''), 'pid': window.get('pid'),
           'title': window.get('title', ''), 'class_name': window.get('class_name', ''),
           'accessible': 'no', 'nodes_scanned': 0, 'depth_limited': False,
           'interactive': {}, 'interactive_total': 0, 'sample': [],
           'vision_fallback': True, 'error': None}
    try:
        root = uia._client.GetRootElement()
        cond = uia._client.CreateTrueCondition()
        children = list(root.FindAll(2, cond))
        target_el = None
        for el in children:
            info = uia._el_info(el, 1)
            if info.get('name') == row['title'] and info.get('class_name') == row['class_name']:
                target_el = el
                break
        if target_el is None:
            raise UIAUnavailable('окно не найдено в root: %r' % row['title'][:80])
        queue = [(target_el, 1)]
        visited = 0
        while queue and visited < max_nodes:
            el, depth = queue.pop(0)
            visited += 1
            info = uia._el_info(el, depth)
            if depth >= max_depth:
                row['depth_limited'] = True
            ctype = _control_type_name(info.get('control_type'))
            if ctype in INTERACTIVE_CONTROL_TYPES:
                row['interactive'][ctype] = row['interactive'].get(ctype, 0) + 1
                row['interactive_total'] += 1
                if len(row['sample']) < sample_max and (info.get('name') or info.get('automation_id')):
                    row['sample'].append({'name': info.get('name', '')[:120],
                                          'automation_id': info.get('automation_id', '')[:120],
                                          'control_type': ctype, 'rect': info.get('rect')})
            if depth < max_depth:
                try:
                    for child in el.FindAll(2, cond):
                        queue.append((child, depth + 1))
                except Exception as e:
                    if row['error'] is None:
                        row['error'] = 'child enumeration failed: %s' % str(e)[:120]
        row['nodes_scanned'] = visited
        if visited == 0 or (visited <= 1 and row['interactive_total'] == 0):
            row['accessible'] = 'no'
        elif row['interactive_total'] >= interactive_min and not row['depth_limited']:
            row['accessible'] = 'yes'
        else:
            row['accessible'] = 'partial'
        row['vision_fallback'] = row['accessible'] != 'yes'
    except Exception as e:
        row['error'] = str(e)[:200]
        row['accessible'] = 'no'
        row['vision_fallback'] = True
    return row


def _recommendations(probe, apps):
    recs = []
    if not probe.get('comtypes'):
        recs.append('comtypes недоступен (%s): UIA-first отключён — pip install comtypes (Windows); '
                    'до этого все target резолвятся через vision-fallback.' % probe.get('platform'))
    if not probe.get('pywinauto'):
        recs.append('pywinauto не установлен (опционально): pip install pywinauto — удобные обёртки поверх UIA '
                    '(backends uia/windows), для аудита достаточно comtypes.')
    for app in apps:
        if app.get('vision_fallback'):
            recs.append('«%s» (%s): accessible=%s, узлов %s, интерактивных %s — резолв target через '
                        'vision-fallback (capture + VLM + match_element), CRITICAL — через gate R-049.'
                        % (app.get('title') or '?', app.get('process') or '?', app.get('accessible'),
                           app.get('nodes_scanned'), app.get('interactive_total')))
    if not recs:
        recs.append('Все проверенные приложения доступны через UIA (accessible=yes) — vision-fallback не требуется.')
    return recs


def run_audit(targets=None, base_dir=None, client_factory=None, max_apps=None, max_depth=None,
              max_nodes=None, write=True):
    """
    R-085: полный аудит UIA на машине (read-only enumeration). targets — фильтр окон по title/process/class
    (подстрока, нормализованно). -> report dict; при write — atomic-запись в data/screen/uia_audit.json
    (redacted, SEC-02) + journal + OBS (screen.uia.audit.*). Без comtypes и без client_factory — UIAUnavailable.
    """
    base = _base(base_dir)
    cfg = (_screen.load_config(base).get('uia') or {})
    max_apps = int(max_apps or cfg.get('max_apps', 12))
    max_depth = int(max_depth or cfg.get('max_depth', 6))
    max_nodes = int(max_nodes or cfg.get('max_nodes', 400))
    interactive_min = int(cfg.get('interactive_min', 1))
    sample_max = int(cfg.get('sample_max', 8))
    probe = probe_backends()
    t0 = time.perf_counter()
    with _LOCK:
        factory = client_factory or _default_client_factory
        try:
            client = factory()
        except UIAUnavailable:
            _obs.inc('screen.uia.audit', result='unavailable', platform=sys.platform)
            raise
        except Exception as e:
            _obs.inc('screen.uia.audit', result='unavailable', platform=sys.platform)
            raise UIAUnavailable('UIA-клиент недоступен: %s' % str(e)[:200])
        uia = _automation.UIABackend(max_depth=max_depth, max_nodes=max_nodes, client=client)
        windows = list_top_windows(uia, max_apps=max_apps)
        if targets:
            needles = [n for n in (_gate.normalize(t) for t in targets) if n]
            if needles:
                windows = [w for w in windows
                           if any(n in _gate.normalize(' '.join([w.get('title') or '', w.get('process') or '',
                                                                 w.get('class_name') or ''])) for n in needles)]
        apps = [audit_app(w, uia, max_depth=max_depth, max_nodes=max_nodes,
                          interactive_min=interactive_min, sample_max=sample_max) for w in windows]
    summary = {
        'apps_total': len(apps),
        'accessible_yes': sum(1 for a in apps if a['accessible'] == 'yes'),
        'accessible_partial': sum(1 for a in apps if a['accessible'] == 'partial'),
        'accessible_no': sum(1 for a in apps if a['accessible'] == 'no'),
        'vision_fallback_apps': [a.get('title') or a.get('process') for a in apps if a.get('vision_fallback')],
    }
    report = {
        'schema_version': 1, 'kind': 'uia-audit', 'generated_at': _ts(), 'platform': sys.platform,
        'backends': probe,
        'limits': {'max_apps': max_apps, 'max_depth': max_depth, 'max_nodes': max_nodes,
                   'interactive_min': interactive_min, 'sample_max': sample_max},
        'targets': [str(t) for t in (targets or [])],
        'apps': apps, 'summary': summary,
        'recommendations': _recommendations(probe, apps),
        'elapsed_ms': round((time.perf_counter() - t0) * 1000, 1),
    }
    report = _screen.redact_obj(report)
    if write:
        _screen._atomic_write_json(_audit_path(base), report)
    _screen.journal_append({'kind': 'uia_audit', 'apps': len(apps), 'accessible_yes': summary['accessible_yes'],
                            'accessible_partial': summary['accessible_partial'],
                            'accessible_no': summary['accessible_no'],
                            'elapsed_ms': report['elapsed_ms']}, base_dir=base)
    _obs.inc('screen.uia.audit', result='ok', platform=sys.platform)
    _obs.gauge('screen.uia.audit.apps', len(apps))
    _obs.gauge('screen.uia.audit.last_ms', report['elapsed_ms'])
    _obs.emit('screen.uia.audit', 'uia audit: %d apps (yes=%d partial=%d no=%d), vision-fallback: %d'
              % (len(apps), summary['accessible_yes'], summary['accessible_partial'], summary['accessible_no'],
                 len(summary['vision_fallback_apps'])),
              platform=sys.platform, apps=len(apps), elapsed_ms=report['elapsed_ms'])
    return report


def load_audit(base_dir=None):
    """Кэшированный отчёт data/screen/uia_audit.json (или None)."""
    return _screen._read_json(_audit_path(base_dir), None) or None


def audit_status(base_dir=None):
    """Read-only статус аудита: probe backends + кэшированный отчёт (без обхода дерева)."""
    report = load_audit(base_dir)
    return {
        'backends': probe_backends(),
        'report_available': report is not None,
        'report_at': (report or {}).get('generated_at'),
        'summary': (report or {}).get('summary'),
        'report_path': os.path.relpath(_audit_path(base_dir), _base(base_dir)),
    }


# ---------------------------------------------------------------------------
# READ-контекст экрана (lane23 SCREEN-GUARD, issue #148): R-089 / SCR-05 — наблюдаемый READ-режим.
# ---------------------------------------------------------------------------


def _foreground_window_title():
    """Best-effort заголовок активного окна (win32gui GetForegroundWindow); '' если недоступно."""
    if sys.platform != 'win32':
        return ''
    try:
        import win32gui
        hwnd = win32gui.GetForegroundWindow()
        return str(win32gui.GetWindowText(hwnd) or '')
    except Exception:
        return ''


def read_context(base_dir=None, client_factory=None, max_windows=None, max_depth=None, max_nodes=None,
                 include_tree=True, window=None, correlation_id=None):
    """
    R-089 READ-режим: read-only snapshot экрана для диалоговых запросов («что видит агент»):
    список top-окон + UIA-дерево активного окна (или окна по фильтру `window`).

    Только enumeration (GetRootElement/FindAll/Current*) — никаких Invoke/SetValue/Select и ввода.
    Тексты redaction: sensitive-поля (пароли/Credential UI) → '***' (guardrails.redact_element),
    SEC-02 секреты → redact_obj. В файлы не пишет (только journal counts + OBS `screen.context.*`).
    -> context dict; без UIA → UIAUnavailable.
    """
    base = _base(base_dir)
    cfg = (_screen.load_config(base).get('uia') or {})
    max_windows = max(1, int(max_windows or cfg.get('max_apps', 12)))
    max_depth = max(1, int(max_depth or 4))
    max_nodes = max(1, int(max_nodes or cfg.get('max_nodes', 400)))
    policy = _guardrails.load_policy(base)
    probe = probe_backends()
    t0 = time.perf_counter()
    tree = []
    truncated = False
    with _LOCK:
        factory = client_factory or _default_client_factory
        try:
            client = factory()
        except UIAUnavailable:
            _obs.inc('screen.context.runs', result='unavailable', platform=sys.platform)
            raise
        except Exception as e:
            _obs.inc('screen.context.runs', result='unavailable', platform=sys.platform)
            raise UIAUnavailable('UIA-клиент недоступен: %s' % str(e)[:200])
        uia = _automation.UIABackend(max_depth=max_depth, max_nodes=max_nodes, client=client)
        windows = list_top_windows(uia, max_apps=max_windows)
        active_title = _foreground_window_title()
        if not active_title and windows:
            active_title = windows[0].get('title') or ''
        for w in windows:
            w['active'] = bool(active_title) and w.get('title') == active_title
        if include_tree:
            needle = _gate.normalize(window) if window else _gate.normalize(active_title)
            root = client.GetRootElement()
            cond = client.CreateTrueCondition()
            target_el = None
            for el in list(root.FindAll(2, cond)):
                info = uia._el_info(el, 1)
                hay = _gate.normalize(' '.join([info.get('name') or '', info.get('class_name') or '']))
                if not needle or needle in hay:
                    target_el = el
                    if not window:
                        break
            if target_el is not None:
                queue = [(target_el, 1)]
                visited = 0
                while queue and visited < max_nodes:
                    el, depth = queue.pop(0)
                    visited += 1
                    node = _guardrails.redact_element(uia._el_info(el, depth), policy)
                    node['control_type_name'] = _control_type_name(node.get('control_type'))
                    tree.append(node)
                    if depth < max_depth:
                        try:
                            for child in el.FindAll(2, cond):
                                queue.append((child, depth + 1))
                        except Exception:
                            pass
                truncated = visited >= max_nodes and bool(queue)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    ctx = {
        'schema_version': 1, 'kind': 'screen-context', 'at': _ts(), 'platform': sys.platform,
        'backends': probe,
        'limits': {'max_windows': max_windows, 'max_depth': max_depth, 'max_nodes': max_nodes,
                   'tree': bool(include_tree)},
        'windows': _screen.redact_obj(windows),
        'active_window': active_title,
        'tree': _screen.redact_obj(tree),
        'tree_truncated': truncated,
        'read_only': True,
        'elapsed_ms': elapsed_ms,
    }
    _screen.journal_append({'kind': 'screen_context', 'windows': len(windows), 'nodes': len(tree),
                            'elapsed_ms': elapsed_ms}, base_dir=base)
    _obs.inc('screen.context.runs', result='ok', platform=sys.platform)
    _obs.gauge('screen.context.last_ms', elapsed_ms)
    _obs.gauge('screen.context.nodes.last', len(tree))
    _obs.emit('screen.context', 'read screen context: %d windows, %d nodes (%s ms)'
              % (len(windows), len(tree), elapsed_ms),
              platform=sys.platform, windows=len(windows), nodes=len(tree), elapsed_ms=elapsed_ms,
              correlation_id=correlation_id or None)
    return ctx


# ---------------------------------------------------------------------------
# lane55 SCREEN-STAB (issue #204): R-176 — resolve vision-index -> UIA с bbox-refinement.
# Когда vision-index match имеет bbox_abs, несколько UIA-элементов могут совпасть по
# имени; выбираем кандидата с max (name-score + 0.3 * IoU(rect, bbox_abs)) — fail-closed
# по min_score (ниже порога — None, дальше vision-fallback, без падения).
# ---------------------------------------------------------------------------


def _rect_list(rect):
    """rect dict {'left','top','right','bottom'} | [x0,y0,x1,y1] -> [x0,y0,x1,y1] | None."""
    if isinstance(rect, dict):
        try:
            return [float(rect['left']), float(rect['top']), float(rect['right']), float(rect['bottom'])]
        except (KeyError, TypeError, ValueError):
            return None
    if isinstance(rect, (list, tuple)) and len(rect) == 4:
        try:
            return [float(v) for v in rect]
        except (TypeError, ValueError):
            return None
    return None


def bbox_iou(a, b):
    """
    IoU двух прямоугольников [x0, y0, x1, y1] (или rect-dict) -> float 0..1 | None при невалидном."""
    ra, rb = _rect_list(a), _rect_list(b)
    if ra is None or rb is None:
        return None
    x0 = max(ra[0], rb[0])
    y0 = max(ra[1], rb[1])
    x1 = min(ra[2], rb[2])
    y1 = min(ra[3], rb[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    area_a = max(0.0, ra[2] - ra[0]) * max(0.0, ra[3] - ra[1])
    area_b = max(0.0, rb[2] - rb[0]) * max(0.0, rb[3] - rb[1])
    union = area_a + area_b - inter
    if union <= 0:
        return None
    return round(inter / union, 4)


def refine_score(score, rect, bbox_abs):
    """
    Комбинированный score: name/automation-id score + бонус 0.3 * IoU с vision bbox_abs
    (без cap — бонус различает дубликаты с одинаковым name-score). Без bbox_abs — исходный score."""
    score = float(score or 0.0)
    iou = bbox_iou(rect, bbox_abs)
    if iou is None:
        return round(score, 4)
    return round(score + 0.3 * iou, 4)


def pick_best_candidate(candidates, bbox_abs=None, min_score=0.5):
    """
    R-176: из кандидатов UIAActionClient.find_candidates выбирает лучшего по refined score
    (vision bbox_abs). -> {'el','info','score','refined': True} | None (score < min_score)."""
    best = None
    for cand in candidates or []:
        if not isinstance(cand, dict):
            continue
        info = cand.get('info') or {}
        refined = refine_score(cand.get('score') or 0.0, info.get('rect'), bbox_abs)
        if best is None or refined > best[0]:
            best = (refined, cand)
    if best is None:
        return None
    score, cand = best
    if score < float(min_score):
        return None
    out = dict(cand)
    out['score'] = round(score, 3)
    out['refined'] = bool(bbox_abs)
    return out


_LOCK = threading.Lock()
