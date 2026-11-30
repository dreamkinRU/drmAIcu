"""lane37 R-118 (ROUTE): политика роутинга — per-kind предпочтения + лимиты (data/router/policy.json).

Read-only к matrix: policy читается и применяется поверх task (preferred_provider per kind, max_vram_gb).
Envelope STORAGE_CONTRACT, fail-closed на unknown schema. Модуль stdlib-only на import.
"""
import json
import os
import threading
import time

SCHEMA = 1
DEFAULTS = {
    'schema': SCHEMA,
    'preferred_provider_by_kind': {},   # {'code': 'ollama', ...}
    'max_vram_gb': None,                # None = без лимита
    'no_cloud': None,                   # None = не задан (обратная совместимость); True = глобальный no-cloud
    'active_profile': None,             # lane49 R-172: 'private' | 'balanced' | 'vibe_coding' | None (ручная policy)
    'updated_at': None,
}

_lock = threading.RLock()
_cache = {'mtime': None, 'data': None}


def _base():
    return os.environ.get('DRMAICU_BASE') or os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))


def policy_path(base=None):
    return os.path.join(base or _base(), 'data', 'router', 'policy.json')


def load_policy(base=None):
    """Загрузка с кэшем по mtime; fail-closed: битый/чужой schema → defaults (без падения)."""
    path = policy_path(base)
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return dict(DEFAULTS)
    with _lock:
        if _cache['mtime'] != mt or _cache['data'] is None:
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    raw = json.load(f)
                if not isinstance(raw, dict) or raw.get('schema') != SCHEMA:
                    _cache['data'] = dict(DEFAULTS)
                else:
                    data = dict(DEFAULTS)
                    data.update({k: v for k, v in raw.items() if k in DEFAULTS})
                    _cache['data'] = data
            except Exception:
                _cache['data'] = dict(DEFAULTS)
            _cache['mtime'] = mt
        return dict(_cache['data'])


def save_policy(patch, base=None):
    """Мутирующая (через REST с origin-guard): merge patch в policy.json (atomic write)."""
    from guards import atomic_write_json
    path = policy_path(base)
    with _lock:
        data = load_policy(base)
        for k in ('preferred_provider_by_kind',):
            if k in patch and isinstance(patch[k], dict):
                merged = dict(data.get(k) or {})
                merged.update({str(kk): str(vv) for kk, vv in patch[k].items()})
                data[k] = merged
            elif k in patch:
                return {'success': False, 'error': '%s должен быть объектом' % k}
        for k in ('max_vram_gb', 'no_cloud', 'active_profile'):
            if k in patch:
                data[k] = patch[k]
        data['updated_at'] = time.time()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        atomic_write_json(path, data)
        _cache['mtime'] = None
        return {'success': True, 'policy': data}


def save_policy_full(patch, base=None):
    """
    lane49 R-172: запись preset'а профиля — preferred_provider_by_kind ЗАМЕНЯЕТСЯ (не merge), как и прочие scalar-ключи. Atomic write + сброс кеша (hot-reload по mtime)."""
    from guards import atomic_write_json
    path = policy_path(base)
    with _lock:
        data = load_policy(base)
        if isinstance(patch.get('preferred_provider_by_kind'), dict):
            data['preferred_provider_by_kind'] = {str(k): str(v) for k, v in patch['preferred_provider_by_kind'].items()}
        for k in ('max_vram_gb', 'no_cloud', 'active_profile'):
            if k in patch:
                data[k] = patch[k]
        data['updated_at'] = time.time()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        atomic_write_json(path, data)
        _cache['mtime'] = None
        return {'success': True, 'policy': data}


def apply_to_task(task, base=None):
    """R-118: применить политику к task: preferred_provider для kind + no_cloud. Read-only."""
    pol = load_policy(base)
    task = dict(task or {})
    kind = str(task.get('kind') or 'chat')
    pref = (pol.get('preferred_provider_by_kind') or {}).get(kind)
    if pref and not task.get('preferred_provider'):
        task['preferred_provider'] = pref
    if pol.get('no_cloud') and task.get('allow_cloud') is None:
        task['allow_cloud'] = False
    # lane49 R-172: active profile private — deny-by-default: no-cloud НЕ отключается явным allow_cloud task'а
    if pol.get('active_profile') == 'private':
        task['allow_cloud'] = False
    if pol.get('active_profile'):
        task.setdefault('profile', pol['active_profile'])
    if pol.get('max_vram_gb') is not None:
        task.setdefault('max_vram_gb', pol['max_vram_gb'])
    return task
