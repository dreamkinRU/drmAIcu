# -*- coding: utf-8 -*-
"""core.sandbox.violations — journal нарушений sandbox + метрика `sandbox_violations_blocked` (OBS-01, R-060).

Append-only `data/sandbox/violations.jsonl` (redaction SEC-02, cap 5 МБ с ротацией).
Каждая запись = блокировка: `record_violation()` пишет journal + `obs.inc('sandbox_violations_blocked')` + `obs.emit('sandbox.violation')`.
"""
import json
import os
import re
import threading
from datetime import datetime, timezone

from core import obs as _obs

MAX_JOURNAL_BYTES = 5 * 1024 * 1024
MAX_JOURNAL_READ = 500

_lock = threading.Lock()

_TOKEN_RE = re.compile(r'(?i)(password|passwd|token|secret|api[_-]?key|authorization|credential)\s*([=:]\s*)["\']?[^\s"\'&,]+')
_URL_USER_RE = re.compile(r'(?i)(https?://)[^/@\s:]+:[^/@\s]+@')


def _redact(value):
    text = str(value or '')
    text = _URL_USER_RE.sub(r'\1***@', text)
    return _TOKEN_RE.sub(r'\1\2***', text)


def _journal_path(journal_path=None):
    if journal_path:
        return journal_path
    from . import VIOLATIONS_PATH
    return VIOLATIONS_PATH


def record_violation(kind, target='', detail='', correlation_id=None, journal_path=None) -> dict:
    """Записать блокировку: journal + counter `sandbox_violations_blocked` + event `sandbox.violation` (OBS-01)."""
    entry = {
        'ts': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'kind': str(kind or 'violation')[:64],
        'target': _redact(target)[:300],
        'detail': _redact(detail)[:500],
        'correlation_id': str(correlation_id or '')[:64],
    }
    path = _journal_path(journal_path)
    try:
        with _lock:
            directory = os.path.dirname(path) or '.'
            os.makedirs(directory, exist_ok=True)
            if os.path.exists(path) and os.path.getsize(path) > MAX_JOURNAL_BYTES:
                with open(path, 'r', encoding='utf-8', errors='replace') as f:
                    lines = f.readlines()
                with open(path, 'w', encoding='utf-8', newline='') as f:
                    f.writelines(lines[-len(lines) // 2:] if lines else [])
            with open(path, 'a', encoding='utf-8', newline='') as f:
                f.write(json.dumps(entry, ensure_ascii=False) + '\n')
    except Exception:
        pass
    _obs.inc('sandbox_violations_blocked', violation_kind=entry['kind'])
    _obs.emit('sandbox.violation', 'sandbox violation blocked: %s' % entry['kind'],
              level='warning', correlation_id=entry['correlation_id'] or None,
              violation_kind=entry['kind'], target=entry['target'])
    return entry


def violations_read(limit=50, journal_path=None) -> list:
    """Последние `limit` записей journal (новые в конце), fail closed → []."""
    path = _journal_path(journal_path)
    try:
        if not os.path.exists(path):
            return []
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            lines = f.readlines()
    except OSError:
        return []
    out = []
    for line in lines[-max(1, min(int(limit or 50), MAX_JOURNAL_READ)):]:
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
            if isinstance(item, dict):
                out.append(item)
        except ValueError:
            continue
    return out
