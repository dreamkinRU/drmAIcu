"""lane38 R-122 (VIBE): пресеты vibe-цикла — data/vibe/presets.json (mode, max_iterations, apply, council...).

Read-only load; save — через REST (origin-guard). Применение пресета к запуску — в routes_vibe.
Модуль stdlib-only на import.
"""
import json
import os
import threading
import time

SCHEMA = 1
DEFAULTS = {'schema': SCHEMA, 'presets': {
    'default': {'mode': 'single', 'max_iterations': 3, 'apply': False},
    'careful': {'mode': 'orchestrated', 'max_iterations': 2, 'apply': False},
    'pipeline': {'mode': 'pipeline', 'max_iterations': 3, 'apply': False},
}, 'updated_at': None}

_lock = threading.RLock()
_cache = {'mtime': None, 'data': None}


def _base():
    return os.environ.get('DRMAICU_BASE') or os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))


def presets_path(base=None):
    return os.path.join(base or _base(), 'data', 'vibe', 'presets.json')


def load_presets(base=None):
    path = presets_path(base)
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return json.loads(json.dumps(DEFAULTS))
    with _lock:
        if _cache['mtime'] != mt or _cache['data'] is None:
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    raw = json.load(f)
                if not isinstance(raw, dict) or raw.get('schema') != SCHEMA or not isinstance(raw.get('presets'), dict):
                    _cache['data'] = json.loads(json.dumps(DEFAULTS))
                else:
                    data = json.loads(json.dumps(DEFAULTS))
                    data['presets'].update(raw['presets'])
                    data['updated_at'] = raw.get('updated_at')
                    _cache['data'] = data
            except Exception:
                _cache['data'] = json.loads(json.dumps(DEFAULTS))
            _cache['mtime'] = mt
        return json.loads(json.dumps(_cache['data']))


def save_preset(name, preset, base=None):
    from guards import atomic_write_json
    name = str(name or '').strip()
    if not name or not isinstance(preset, dict):
        return {'success': False, 'error': 'name и preset обязательны'}
    data = load_presets(base)
    data['presets'][name] = {k: preset[k] for k in ('mode', 'max_iterations', 'apply', 'council') if k in preset}
    data['updated_at'] = time.time()
    path = presets_path(base)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    atomic_write_json(path, data)
    _cache['mtime'] = None
    return {'success': True, 'name': name, 'preset': data['presets'][name]}
