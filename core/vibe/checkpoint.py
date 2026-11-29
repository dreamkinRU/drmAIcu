# -*- coding: utf-8 -*-
"""core.vibe.checkpoint — Lane7 LOOPS (Phase D, issue #118): R-058 AGENT-02 — checkpoint/resume для long-running loops.

Per-run checkpoint-файлы `data/vibe/checkpoints/<run_id>.json` (runtime dir — в .gitignore): пишутся после
каждого шага vibe-цикла (`loop.py::_checkpoint`), читаются при `resume` — kill -9 → процесс убит →
новый процесс читает последний checkpoint с диска и продолжает с последней контрольной точки, а не с начала.

Контракт:
- `save_checkpoint(run_id: str, step: str, state: dict) -> error str | None`
- `load_checkpoint(run_id: str) -> dict | None`  (None — checkpoint нет; CORRUPT/UNKNOWN_SCHEMA → RuntimeError, fail closed)
- `list_checkpoints() -> list[dict]`

STORAGE_CONTRACT §8.1: envelope `{owner, schema_version, data}` (`guards.storage_envelope`), запись только
через `guards.atomic_write_json` (tmp O_EXCL|O_NOFOLLOW → flush → fsync → os.replace → fsync dir),
fail closed на unknown schema_version (`guards.load_json_storage` + `guards.storage_write_guard` — no downgrade,
перезапись чужой версии запрещена). run_id валидируется (path traversal → ValueError), symlink/reparse → отказ.

Local-first: всё локально на диске (data/vibe), без облака. Секреты — redaction (SEC-02) на уровне loop
(checkpoint пишется уже redacted run).
"""
import os
import re
import time

from guards import (atomic_write_json, is_link_or_reparse, load_json_storage,
                    storage_envelope, storage_write_guard)

from . import OWNER, SCHEMA_VERSION, VIBE_DIR

CHECKPOINTS_DIR = os.path.join(VIBE_DIR, 'checkpoints')

MAX_LIST = 500

_RUN_ID_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}')


def _dir(base_dir=None):
    root = os.path.abspath(base_dir) if base_dir else VIBE_DIR
    return os.path.join(root, 'checkpoints')


def _path(run_id, base_dir=None):
    rid = str(run_id or '')
    if not _RUN_ID_RE.fullmatch(rid) or rid in ('.', '..'):
        raise ValueError('bad run_id (path traversal?): %r' % (run_id,))
    return os.path.join(_dir(base_dir), rid + '.json')


def save_checkpoint(run_id, step, state, base_dir=None):
    """Atomic envelope-запись checkpoint. -> error str | None (write guard: unknown schema_version → отказ, no downgrade)."""
    path = _path(run_id, base_dir)
    err = storage_write_guard(path, SCHEMA_VERSION)
    if err:
        return err
    data = {
        'run_id': str(run_id),
        'step': str(step or ''),
        'state': state if isinstance(state, dict) else {'value': state},
        'saved_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
    }
    atomic_write_json(path, storage_envelope(OWNER, data, SCHEMA_VERSION))
    return None


def load_checkpoint(run_id, base_dir=None):
    """-> checkpoint dict | None (MISSING). Fail closed: CORRUPT/UNKNOWN_SCHEMA/symlink/run_id mismatch → RuntimeError (no downgrade)."""
    path = _path(run_id, base_dir)
    if is_link_or_reparse(path):
        raise RuntimeError('CORRUPT: checkpoint is symlink/reparse point: %s' % path)
    res = load_json_storage(path, SCHEMA_VERSION)
    if res['state'] == 'MISSING':
        return None
    if res['state'] != 'OK':
        raise RuntimeError('%s: %s' % (res['state'], res.get('error', '')))
    data = res['data']
    if not isinstance(data, dict) or data.get('run_id') != str(run_id):
        raise RuntimeError('CORRUPT: checkpoint run_id mismatch: %s' % path)
    return data


def list_checkpoints(base_dir=None, limit=MAX_LIST):
    """-> list[dict] (по saved_at/mtime desc). Невалидные файлы — маркером {'run_id', 'error': state}, без data (fail closed)."""
    d = _dir(base_dir)
    if not os.path.isdir(d):
        return []
    try:
        limit = max(1, min(int(limit), MAX_LIST))
    except (TypeError, ValueError):
        limit = MAX_LIST
    names = [n for n in os.listdir(d) if n.endswith('.json')]
    names.sort(key=lambda n: os.path.getmtime(os.path.join(d, n)), reverse=True)
    out = []
    for name in names[:limit]:
        path = os.path.join(d, name)
        stem = name[:-len('.json')]
        if is_link_or_reparse(path):
            out.append({'run_id': stem, 'error': 'CORRUPT: symlink/reparse point'})
            continue
        res = load_json_storage(path, SCHEMA_VERSION)
        if res['state'] == 'OK' and isinstance(res['data'], dict) and res['data'].get('run_id'):
            out.append(res['data'])
        else:
            out.append({'run_id': stem, 'error': res['state']})
    out.sort(key=lambda c: str(c.get('saved_at') or ''), reverse=True)
    return out


__all__ = ['CHECKPOINTS_DIR', 'save_checkpoint', 'load_checkpoint', 'list_checkpoints']
