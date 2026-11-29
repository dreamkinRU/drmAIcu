# -*- coding: utf-8 -*-
"""core.screen.index — lane18 SCREEN-UIA (issue #138): R-086 / SCR-02 — vision-контур экрана + постоянная индексация.

Пайплайн: скриншот (core.screen.capture) → локальная vision-модель (core.screen.vision, Ollama Qwen2-VL tiers,
VRAM-aware pick_tier + eviction) → структурированное описание экрана (элементы с bbox, текст, состояния) →
хранение в data/screen/index/ (latest.json + entries/<ts>.json, retention, .gitignore) → query по индексу.

VRAM-aware: refresh не запускается одновременно с самим собой (lock) и перед VLM- вызовом читает
read-only снапшоты: obs.sample_resources() (VRAM usage) + core.router.matrix get_matrix().stats()
(vram_free_gb, models) — Resource Governor / router matrix только read-only вызовы, без записей.
Облако НЕ используется (ADR-13: vision только локально).

Модуль stdlib-only на import; capture/vision/router — lazy. В тестах — моки (capture_fn/vision_fn/resources_fn),
без скачивания моделей.
"""
import json
import os
import re
import threading
import time
from datetime import datetime, timezone

from core import obs as _obs
from core import screen as _screen
from core.screen import gate as _gate
from core.screen import vision as _vision

CONTOUR_PROMPT = (
    'Опиши этот скриншот как структурированный "vision-контур" экрана для индексации (только чтение, без действий). '
    'Верни СТРОГО JSON: {"summary": "кратко, что на экране (1-2 предложения)", "active_window": "заголовок активного окна", '
    '"elements": [{"label": "подпись элемента", "role": "button|input|text|window|menu|tab|other", '
    '"bbox": [x0, y0, x1, y1], "text": "видимый текст элемента, если есть", "state": "active|disabled|checked|readonly|..."}], '
    '"notable_states": ["что выделено/активно/открыто"]}. '
    'bbox — нормализованные координаты 0..1 (доля ширины/высоты скриншота). '
    'Элементов не больше 200, только реально видимые интерактивные и текстовые блоки.'
)

_JSON_BLOCK_RE = re.compile(r'(\{.*\}|\[.*\])', re.S)

MAX_LABEL = 200
MAX_TEXT = 300
MAX_STATE = 60


def _ts():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _base(base_dir=None):
    return base_dir or _screen.SCREEN_DIR


def _index_dir(base_dir=None):
    return os.path.join(_base(base_dir), 'index')


def _entries_dir(base_dir=None):
    return os.path.join(_index_dir(base_dir), 'entries')


def _latest_path(base_dir=None):
    return os.path.join(_index_dir(base_dir), 'latest.json')


def _default_capture():
    from core.screen.capture import capture
    return lambda monitor=0: capture(monitor=monitor, cache=True)


def _default_vision():
    from core.screen.vision import describe
    return lambda image_png, prompt, model=None: describe(image_png, prompt, model=model)


def parse_contour(text):
    """
    Ленивый парсинг ответа VLM (vision-контур): {'summary','active_window','elements','notable_states'}.
    elements: {'label','role','bbox' (0..1, 4 числа) | None,'text','state'} с cap-ами длин. Fallback: пустой контур.
    """
    raw = str(text or '')
    data = None
    m = _JSON_BLOCK_RE.search(raw)
    if m:
        try:
            data = json.loads(m.group(1))
        except ValueError:
            data = None
    if not isinstance(data, dict):
        return {'summary': raw.strip()[:1000], 'active_window': '', 'elements': [], 'notable_states': []}
    elements = []
    for el in data.get('elements') or []:
        if not isinstance(el, dict):
            continue
        bbox = el.get('bbox')
        if not (isinstance(bbox, (list, tuple)) and len(bbox) == 4):
            bbox = None
        else:
            try:
                bbox = [round(max(0.0, min(1.0, float(v))), 4) for v in bbox]
            except (TypeError, ValueError):
                bbox = None
        elements.append({
            'label': str(el.get('label') or el.get('name') or '')[:MAX_LABEL],
            'role': str(el.get('role') or 'other')[:40],
            'bbox': bbox,
            'text': str(el.get('text') or '')[:MAX_TEXT],
            'state': str(el.get('state') or '')[:MAX_STATE],
        })
    notable = data.get('notable_states')
    if not isinstance(notable, list):
        notable = []
    return {
        'summary': str(data.get('summary') or '')[:1000],
        'active_window': str(data.get('active_window') or '')[:200],
        'elements': elements,
        'notable_states': [str(s)[:200] for s in notable][:50],
    }


def _bbox_abs(bbox, width, height):
    if not (isinstance(bbox, (list, tuple)) and len(bbox) == 4 and width and height):
        return None
    try:
        x0, y0, x1, y1 = (float(v) for v in bbox)
    except (TypeError, ValueError):
        return None
    w, h = float(width), float(height)
    return [max(0, min(int(round(x0 * w)), int(w) - 1)),
            max(0, min(int(round(y0 * h)), int(h) - 1)),
            max(0, min(int(round(x1 * w)), int(w) - 1)),
            max(0, min(int(round(y1 * h)), int(h) - 1))]


def _router_snapshot():
    """
    Read-only снапшот router matrix (VRAM-aware, R-086): читает data/router/matrix.json через
    guards.load_json_storage (только чтение, fail-closed) + живой VRAM из obs — без каких-либо записей
    в router matrix / Resource Governor (никаких get_matrix()/register/record_result).
    """
    try:
        from guards import load_json_storage
        from core.router.matrix import MATRIX_SCHEMA_VERSION, default_data_dir
        path = os.path.join(default_data_dir(), 'matrix.json')
        res = load_json_storage(path, MATRIX_SCHEMA_VERSION)
        if res.get('state') != 'OK' or not isinstance(res.get('data'), dict):
            return {'source': 'data/router/matrix.json', 'state': res.get('state'), 'models': 0}
        data = res['data']
        stats = data.get('stats') or {}
        models = data.get('models') or {}
        vram_free = None
        try:
            vram = (_obs.sample_resources().get('vram') or {})
            if vram.get('supported') and vram.get('total_gb'):
                vram_free = round(float(vram['total_gb']) - float(vram.get('used_gb') or 0), 1)
        except Exception:
            pass
        total_runs = int(stats.get('total_runs') or 0)
        local_runs = int(stats.get('local_runs') or 0)
        return {'source': 'data/router/matrix.json', 'state': 'OK', 'models': len(models),
                'vram_free_gb': vram_free, 'total_runs': total_runs, 'local_runs': local_runs,
                'local_model_utilization_rate': round(local_runs / total_runs, 4) if total_runs else None}
    except Exception:
        return {}


def _score_element(el, qn):
    if not qn:
        return 0.0
    best = _gate.element_score(el, qn)
    for field in ('text', 'state'):
        cand = _gate.normalize(el.get(field))
        if not cand:
            continue
        if cand == qn:
            best = max(best, 1.0)
        elif qn in cand or cand in qn:
            best = max(best, 0.8)
    return best


class ScreenIndexer:
    """Vision-контур + индексация экрана в data/screen/index/ (R-086). refresh — под lock, VRAM-aware."""

    def __init__(self, base_dir=None, resources_fn=None):
        self._base_dir = base_dir
        self._resources_fn = resources_fn or (lambda: _obs.sample_resources())
        self._lock = threading.RLock()

    def _cfg(self):
        return _screen.load_config(_base(self._base_dir)).get('index') or {}

    def _vram_snapshot(self):
        res = self._resources_fn()
        return {'vram_usage': _vision.vram_usage(res), 'vram_mb': _vision.vram_used_mb(res)}

    def refresh(self, monitor=0, model=None, capture_fn=None, vision_fn=None):
        """
        Скриншот → локальная VLM (CONTOUR_PROMPT) → структурированный документ → data/screen/index/.
        -> {'success': True, 'document': {...}, 'stored': path} | {'success': False, 'code': ...}.
        """
        cfg = self._cfg()
        max_elements = int(cfg.get('max_elements', 200))
        t0 = time.perf_counter()
        with self._lock:
            vram_snap = self._vram_snapshot()
            router_snap = _router_snapshot()
            usage = vram_snap.get('vram_usage')
            if usage is not None:
                _obs.gauge('screen.vram.utilization', round(usage, 4))
            cap = capture_fn or _default_capture()
            vis = vision_fn or _default_vision()
            try:
                shot = cap(monitor=monitor)
            except Exception as e:
                _obs.inc('screen.index.refresh', result='capture_failed')
                _obs.emit('screen.index.refresh', 'capture failed: %s' % str(e)[:120], level='warning')
                return {'success': False, 'code': 'capture_unavailable', 'error': str(e)[:200]}
            png = shot.get('png')
            width, height = shot.get('width'), shot.get('height')
            if not png:
                _obs.inc('screen.index.refresh', result='capture_empty')
                return {'success': False, 'code': 'capture_empty', 'error': 'empty shot'}
            try:
                res = vis(png, CONTOUR_PROMPT, model=model)
            except Exception as e:
                _obs.inc('screen.index.refresh', result='vision_failed')
                _obs.emit('screen.index.refresh', 'vision failed: %s' % str(e)[:120], level='warning')
                return {'success': False, 'code': 'vision_unavailable', 'error': str(e)[:300]}
            res = res if isinstance(res, dict) else {}
            contour = parse_contour(res.get('text') or '')
            if not contour['elements'] and isinstance(res.get('elements'), list) and res['elements']:
                contour['elements'] = [{
                    'label': str(el.get('label') or el.get('name') or '')[:MAX_LABEL],
                    'role': str(el.get('role') or 'other')[:40],
                    'bbox': el.get('bbox') if isinstance(el.get('bbox'), (list, tuple)) and len(el['bbox']) == 4 else None,
                    'text': '', 'state': '',
                } for el in res['elements'] if isinstance(el, dict)][:max_elements]
            elements = []
            for el in contour['elements'][:max_elements]:
                el = dict(el)
                el['bbox_abs'] = _bbox_abs(el.get('bbox'), width, height)
                elements.append(el)
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
            at = _ts()
            doc = {
                'schema_version': 1, 'kind': 'screen-index', 'at': at,
                'monitor': int(monitor or 0),
                'shot': {'width': width, 'height': height, 'at': shot.get('at'),
                         'backend': shot.get('backend'), 'bytes': shot.get('bytes'),
                         'cache_path': shot.get('cache_path')},
                'model': res.get('model'), 'tier': res.get('tier'),
                'vram_mb': res.get('vram_mb'), 'vram_usage': vram_snap.get('vram_usage'),
                'router': router_snap,
                'elapsed_ms': elapsed_ms,
                'summary': contour['summary'], 'active_window': contour['active_window'],
                'notable_states': contour['notable_states'],
                'elements': elements,
                'prompt_chars': len(CONTOUR_PROMPT),
            }
            doc = _screen.redact_obj(doc)
            stored = self._store(doc)
            _screen.journal_append({'kind': 'index', 'model': doc.get('model'), 'tier': doc.get('tier'),
                                    'elements': len(elements), 'chars': len(doc.get('summary') or ''),
                                    'elapsed_ms': elapsed_ms, 'vram_mb': doc.get('vram_mb'),
                                    'vram_usage': doc.get('vram_usage')}, base_dir=_base(self._base_dir))
            _obs.inc('screen.index.refresh', result='ok', tier=str(doc.get('tier') or ''))
            _obs.gauge('screen.index.last_ms', elapsed_ms)
            _obs.gauge('screen.index.elements.last', len(elements))
            _obs.gauge('screen.index.vram_mb.last', doc.get('vram_mb') if isinstance(doc.get('vram_mb'), int) else -1)
            _obs.emit('screen.index.refresh', 'indexed via %s (%s): %d elements, %s ms'
                      % (doc.get('model'), doc.get('tier'), len(elements), elapsed_ms),
                      model=doc.get('model'), tier=doc.get('tier'), elements=len(elements),
                      elapsed_ms=elapsed_ms, vram_mb=doc.get('vram_mb'))
            return {'success': True, 'document': doc, 'stored': stored}

    def _store(self, doc):
        base = _base(self._base_dir)
        entries = _entries_dir(base)
        os.makedirs(entries, exist_ok=True)
        import uuid
        fname = 'entry_%s_%s.json' % (doc['at'].replace(':', '').replace('-', ''), uuid.uuid4().hex[:6])
        path = os.path.join(entries, fname)
        _screen._atomic_write_json(path, doc)
        _screen._atomic_write_json(_latest_path(base), doc)
        max_entries = int(self._cfg().get('max_entries', 50))
        try:
            files = sorted(f for f in os.listdir(entries) if f.endswith('.json'))
            for old in files[:-max_entries] if len(files) > max_entries else []:
                os.remove(os.path.join(entries, old))
        except OSError:
            pass
        return os.path.relpath(path, base)

    def latest(self):
        """Последний документ индекса (latest.json), иначе None."""
        doc = _screen._read_json(_latest_path(self._base_dir), None)
        return doc if isinstance(doc, dict) else None

    def entries(self, limit=10):
        """Последние N entries (новые первые) — метаданные + summary, без полного списка элементов."""
        entries_dir = _entries_dir(self._base_dir)
        try:
            files = sorted((f for f in os.listdir(entries_dir) if f.endswith('.json')), reverse=True)
        except OSError:
            return []
        out = []
        for f in files[:max(1, int(limit))]:
            doc = _screen._read_json(os.path.join(entries_dir, f), None)
            if isinstance(doc, dict):
                out.append({'file': f, 'at': doc.get('at'), 'model': doc.get('model'),
                            'tier': doc.get('tier'), 'elements': len(doc.get('elements') or []),
                            'summary': (doc.get('summary') or '')[:200],
                            'active_window': doc.get('active_window')})
        return out

    def query(self, q, limit=20):
        """
        Поиск по индексу (latest + несколько последних entries): нормализованный запрос → matches
        (элементы с score ≥ 0.5 + совпадение по summary). -> {'query','matches','scanned_docs'}.
        """
        cfg = self._cfg()
        limit = max(1, min(int(limit), int(cfg.get('query_limit_max', 50))))
        history_scan = max(1, int(cfg.get('history_scan', 5)))
        qn = _gate.normalize(q)
        if not qn:
            return {'query': str(q or ''), 'matches': [], 'scanned_docs': 0}
        docs = []
        latest = self.latest()
        if latest is not None:
            docs.append(('latest', latest))
        for e in self.entries(limit=history_scan):
            doc = _screen._read_json(os.path.join(_entries_dir(self._base_dir), e['file']), None)
            if isinstance(doc, dict) and (not docs or doc.get('at') != docs[0][1].get('at')):
                docs.append((e['file'], doc))
        matches = []
        for source, doc in docs:
            summary_n = _gate.normalize(doc.get('summary'))
            if qn and summary_n and (qn in summary_n or summary_n in qn):
                matches.append({'source': source, 'at': doc.get('at'), 'kind': 'summary',
                                'label': (doc.get('summary') or '')[:200],
                                'active_window': doc.get('active_window'), 'score': 0.6,
                                'model': doc.get('model')})
            for el in doc.get('elements') or []:
                if not isinstance(el, dict):
                    continue
                score = _score_element(el, qn)
                if score >= _gate.MIN_MATCH_SCORE:
                    matches.append({'source': source, 'at': doc.get('at'), 'kind': 'element',
                                    'label': el.get('label'), 'role': el.get('role'),
                                    'text': el.get('text'), 'state': el.get('state'),
                                    'bbox': el.get('bbox'), 'bbox_abs': el.get('bbox_abs'),
                                    'score': round(score, 3), 'model': doc.get('model')})
        matches.sort(key=lambda m: m['score'], reverse=True)
        return {'query': str(q or ''), 'matches': matches[:limit], 'scanned_docs': len(docs)}

    def status(self):
        """Read-only статус индекса: latest-мета, entries, размер, VRAM now, router snapshot, limits."""
        base = _base(self._base_dir)
        latest = self.latest()
        entries = self.entries(limit=int(self._cfg().get('max_entries', 50)))
        dir_bytes = 0
        try:
            for root, _dirs, files in os.walk(_index_dir(base)):
                for f in files:
                    try:
                        dir_bytes += os.path.getsize(os.path.join(root, f))
                    except OSError:
                        pass
        except OSError:
            pass
        res = self._resources_fn()
        return {
            'index_dir': os.path.relpath(_index_dir(base), base),
            'available': latest is not None,
            'entries': len(entries),
            'dir_bytes': dir_bytes,
            'latest': (None if latest is None else {
                'at': latest.get('at'), 'model': latest.get('model'), 'tier': latest.get('tier'),
                'vram_mb': latest.get('vram_mb'), 'vram_usage': latest.get('vram_usage'),
                'elapsed_ms': latest.get('elapsed_ms'),
                'elements': len(latest.get('elements') or []),
                'summary': (latest.get('summary') or '')[:300],
                'active_window': latest.get('active_window'),
                'shot': latest.get('shot'),
            }),
            'resources_now': {'ram': (res or {}).get('ram'), 'vram': (res or {}).get('vram')},
            'vram_usage_now': _vision.vram_usage(res),
            'router': _router_snapshot(),
            'limits': self._cfg(),
        }


_INDEXER = None
_LOCK = threading.Lock()


def get_indexer():
    global _INDEXER
    with _LOCK:
        if _INDEXER is None:
            _INDEXER = ScreenIndexer()
        return _INDEXER


def reset_indexer():
    global _INDEXER
    with _LOCK:
        _INDEXER = None


def refresh(monitor=0, model=None):
    return get_indexer().refresh(monitor=monitor, model=model)


def status():
    return get_indexer().status()


def latest():
    return get_indexer().latest()


def query(q, limit=20):
    return get_indexer().query(q, limit=limit)


# --- lane22 SCREEN-UIA2 (issue #147): R-087 — vision-index → UIA element --------


def uia_needles(el):
    """
    R-087: из element vision-индекса — needle-строки для UIA-first резолва (match по UIA Name/AutomationId):
    сначала label, затем text (нормализованные дубликаты убраны, max 4).
    """
    if not isinstance(el, dict):
        return []
    out = []
    for field in ('label', 'text'):
        v = str(el.get(field) or '').strip()
        if v and _gate.normalize(v) not in [_gate.normalize(n) for n in out]:
            out.append(v)
    return out[:4]


def resolve(q, limit=10):
    """
    R-087: query индекса + для каждого element-match — uia_needles (для UIA-first) и point (центр bbox_abs).
    -> {'query', 'matches': [..., {'uia_needles', 'point'}], 'scanned_docs'}.
    """
    res = get_indexer().query(q, limit=limit)
    matches = []
    for m in res.get('matches') or []:
        m = dict(m) if isinstance(m, dict) else {'label': str(m)}
        if m.get('kind') == 'element':
            m['uia_needles'] = uia_needles(m)
            bbox = m.get('bbox_abs')
            if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
                try:
                    m['point'] = [int(round((float(bbox[0]) + float(bbox[2])) / 2)),
                                  int(round((float(bbox[1]) + float(bbox[3])) / 2))]
                except (TypeError, ValueError):
                    m['point'] = None
            else:
                m['point'] = None
        matches.append(m)
    return {'query': res.get('query'), 'matches': matches, 'scanned_docs': res.get('scanned_docs')}
