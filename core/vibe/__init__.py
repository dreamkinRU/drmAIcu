# -*- coding: utf-8 -*-
"""core.vibe — Lane4 VIBE (Phase C, issue #110): VIBE-01/02/03 — R-054..R-056.

- VIBE-01 (R-054) `loop.py`: vibe-coding loop «сказал → понял → сгенерировал патч →
  проверил (tsc/pytest на overlay) → согласовал → применил через PATCHMASTER» → self-check.
- VIBE-02 (R-055) `orchestrator.py`: multi-model orchestration для длинных задач
  (генерация несколькими моделями → self-check → judge, R-020), маршрутизация моделей
  внутри одной задачи (core/router/matrix.py — параллельная lane, lazy import).
- VIBE-03 (R-056) `healing.py`: self-healing — auto-retry при падении тестов с другой
  моделью/промптом, escalation после N подряд без участия пользователя.

Local-first: дефолт — локальные модели; checkpoint/resume обязателен (kill -9 → resume);
секреты — только OS credential store; redaction в journal/логах (SEC-02).

Persistence (STORAGE_CONTRACT §8.1): `data/vibe/state.json` — envelope
`{owner: "core/vibe", schema_version: 1, data: {runs, counters}}` (atomic replace,
fail closed на unknown schema_version, без downgrade); `data/vibe/journal.jsonl` —
append-only journal (redaction, cap по размеру); `data/vibe/confirmations.json` —
single-use confirmation tokens для CRITICAL apply (core/plugins/confirmations.py,
TTL 15 мин, params-hash). Runtime-файлы — в .gitignore, в git только README.
"""
import json
import os
import re
import threading
import time
import uuid

from guards import (atomic_write_json, is_link_or_reparse, load_json_storage,
                    storage_envelope, storage_write_guard)

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VIBE_DIR = os.path.join(BASE, 'data', 'vibe')
STATE_PATH = os.path.join(VIBE_DIR, 'state.json')
JOURNAL_PATH = os.path.join(VIBE_DIR, 'journal.jsonl')
CONFIRMATIONS_PATH = os.path.join(VIBE_DIR, 'confirmations.json')

OWNER = 'core/vibe'
SCHEMA_VERSION = 1

MAX_RUNS = 100
MAX_JOURNAL_BYTES = 5 * 1024 * 1024
MAX_JOURNAL_READ = 500

CONFIRMATION_PLUGIN = 'vibe'
CONFIRMATION_CAPABILITY = 'patch.apply'

_SECRET_KEY_RE = re.compile(r'(?i)(password|passwd|token|secret|api[_-]?key|authorization|credential)')

_lock = threading.RLock()
_state_cache = {}


def _paths(base_dir=None):
    root = os.path.abspath(base_dir) if base_dir else VIBE_DIR
    return {
        'dir': root,
        'state': os.path.join(root, 'state.json'),
        'journal': os.path.join(root, 'journal.jsonl'),
        'confirmations': os.path.join(root, 'confirmations.json'),
    }


def _redact(value):
    """SEC-02 redaction: api.shared.redact_text (lazy, без cycle на import), fallback — regex по ключам."""
    try:
        from api.shared import redact_text
        return redact_text(value)
    except Exception:
        return _SECRET_KEY_RE.sub('***', str(value or ''))


def redact_obj(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            key = str(k)
            if isinstance(v, str):
                out[key] = '***' if _SECRET_KEY_RE.search(key) else _redact(v)
            else:
                out[key] = redact_obj(v)
        return out
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v) for v in obj]
    if isinstance(obj, str):
        return _redact(obj)
    return obj


def new_run_id():
    return time.strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:12]


def empty_state():
    return {
        'runs': {},
        'counters': {
            'runs_total': 0,
            'runs_success': 0,
            'first_iteration_success': 0,
            'heal_retries': 0,
            'escalations': 0,
            'applied': 0,
            'cancelled': 0,
        },
        'updated_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
    }


def load_state(base_dir=None):
    """-> (data:dict, error:str|None). Fail closed: UNKNOWN_SCHEMA/CORRUPT → data=None + error (no downgrade)."""
    p = _paths(base_dir)
    with _lock:
        cached = _state_cache.get(p['state'])
    if cached is not None:
        return cached, None
    res = load_json_storage(p['state'], SCHEMA_VERSION)
    if res['state'] == 'MISSING':
        return None, None
    if res['state'] != 'OK':
        return None, '%s: %s' % (res['state'], res.get('error', ''))
    data = res['data']
    if not isinstance(data, dict):
        return None, 'CORRUPT: state data is not an object'
    data.setdefault('runs', {})
    data.setdefault('counters', empty_state()['counters'])
    with _lock:
        _state_cache[p['state']] = data
    return data, None


def save_state(data, base_dir=None):
    """Atomic envelope write. Fail closed: существующий state с unknown schema_version → refuse (no downgrade). -> error str|None."""
    p = _paths(base_dir)
    err = storage_write_guard(p['state'], SCHEMA_VERSION)
    if err:
        return err
    data = dict(data or {})
    data['updated_at'] = time.strftime('%Y-%m-%dT%H:%M:%S')
    payload = storage_envelope(OWNER, data, SCHEMA_VERSION)
    atomic_write_json(p['state'], payload)
    with _lock:
        _state_cache[p['state']] = data
    return None


def reset_cache():
    """Сброс in-memory cache (tests)."""
    with _lock:
        _state_cache.clear()


def journal_append(entry, base_dir=None):
    """Append-only JSONL journal с redaction (SEC-02) и cap по размеру. -> entry (redacted)."""
    p = _paths(base_dir)
    os.makedirs(p['dir'], exist_ok=True)
    rec = dict(entry or {})
    rec['ts'] = time.strftime('%Y-%m-%dT%H:%M:%S')
    rec = redact_obj(rec)
    line = json.dumps(rec, ensure_ascii=False) + '\n'
    with _lock:
        try:
            size = os.path.getsize(p['journal']) if os.path.exists(p['journal']) else 0
            if size > MAX_JOURNAL_BYTES:
                _rotate_journal_locked(p['journal'])
            if is_link_or_reparse(p['journal']):
                raise ValueError('journal is symlink/reparse point: %s' % p['journal'])
            with open(p['journal'], 'a', encoding='utf-8') as f:
                f.write(line)
                f.flush()
                os.fsync(f.fileno())
        except OSError:
            pass
    return rec


def _rotate_journal_locked(path):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            lines = f.readlines()
        keep = lines[-(MAX_JOURNAL_READ):] if lines else []
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            f.writelines(keep)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        pass


def journal_read(limit=200, run_id=None, base_dir=None):
    """-> list[dict] (последние limit, фильтр по run_id). Read-only."""
    p = _paths(base_dir)
    if not os.path.exists(p['journal']) or is_link_or_reparse(p['journal']):
        return []
    try:
        with open(p['journal'], 'r', encoding='utf-8') as f:
            lines = f.readlines()
    except OSError:
        return []
    try:
        limit = max(1, min(int(limit), MAX_JOURNAL_READ))
    except (TypeError, ValueError):
        limit = 200
    rows = []
    for ln in lines[-limit:]:
        ln = ln.strip()
        if not ln:
            continue
        try:
            rows.append(json.loads(ln))
        except ValueError:
            continue
    if run_id:
        rows = [r for r in rows if r.get('run_id') == run_id]
    return rows


def confirmation_manager(base_dir=None):
    """Single-use confirmation tokens для CRITICAL apply (семантика Capability Gateway: TTL 15 мин, params-hash).

    Использует core/plugins/confirmations.py как есть (read-only), своё хранилище data/vibe/confirmations.json."""
    from core.plugins.confirmations import ConfirmationManager
    p = _paths(base_dir)
    os.makedirs(p['dir'], exist_ok=True)
    return ConfirmationManager(path=p['confirmations'])


__all__ = [
    'BASE', 'VIBE_DIR', 'STATE_PATH', 'JOURNAL_PATH', 'CONFIRMATIONS_PATH',
    'OWNER', 'SCHEMA_VERSION', 'MAX_RUNS', 'MAX_JOURNAL_BYTES', 'MAX_JOURNAL_READ',
    'CONFIRMATION_PLUGIN', 'CONFIRMATION_CAPABILITY',
    'new_run_id', 'empty_state', 'load_state', 'save_state', 'reset_cache',
    'journal_append', 'journal_read', 'redact_obj', 'confirmation_manager',
]
