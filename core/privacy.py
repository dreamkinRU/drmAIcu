# -*- coding: utf-8 -*-
"""core.privacy — R-099 (LOCAL-05, lane29 PRIVACY, issue #159): глобальный privacy_mode.

Семантика (fail-closed):
- privacy_mode=ON -> ЛЮБОЙ внешний (non-loopback) вызов запрещён ДО сети: router/failover cloud-hops
  исключаются из цепочки и блокируются в run() (core/router/failover.py), MCP external (non-loopback)
  отклоняется в core/mcp/transports.validate_mcp_url, исходящие URL провайдеров — только loopback
  (failover.guarded_base_url);
- redaction секретов (SEC-02) — ВСЕГДА, даже при выключенном privacy_mode: redact()/redact_obj()
  используют api.shared.redact_text в точке исходящего запроса (lazy-import, fallback — локальный regex);
- состояние — envelope STORAGE_CONTRACT §8.1 в data/privacy/state.json (owner 'privacy', schema_version 1,
  atomic write fsync, fail-closed на unknown schema_version — no downgrade; CORRUPT/UNKNOWN_SCHEMA трактуем
  как privacy_mode=ON, MISSING — как OFF); журнал data/privacy/journal.jsonl (redaction, cap по байтам).

Модуль stdlib-only на import (как guards.py) — без nicegui/fastapi; api.shared импортируется лениво.
Пути DATA_DIR/STATE_PATH/JOURNAL_PATH — module-level, тесты монтируют в tmp_path.
"""
import ipaddress
import json
import os
import re
import socket
import threading
from datetime import datetime, timezone
from urllib.parse import urlparse

from guards import atomic_write_json, load_json_storage, storage_envelope, storage_write_guard

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE, 'data', 'privacy')
STATE_PATH = os.path.join(DATA_DIR, 'state.json')
JOURNAL_PATH = os.path.join(DATA_DIR, 'journal.jsonl')

OWNER = 'privacy'
SCHEMA_VERSION = 1

MAX_JOURNAL_BYTES = 1024 * 1024
MAX_JOURNAL_READ = 200

_SECRET_KEY_RE = re.compile(r'(?i)(password|passwd|token|secret|api[_-]?key|authorization|credential)')

_lock = threading.RLock()


class PrivacyBlocked(Exception):
    """privacy_mode=ON: внешний вызов запрещён fail-closed. .code='privacy_mode', .kind, .detail."""

    def __init__(self, kind, detail=''):
        self.code = 'privacy_mode'
        self.kind = str(kind or 'external')
        self.detail = str(detail or '')
        super().__init__('privacy_mode=ON: внешний вызов запрещён (%s%s)' % (
            self.kind, ': ' + self.detail if self.detail else ''))


def _ts_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _redact(value):
    """SEC-02 redaction: api.shared.redact_text (единая точка), fallback — локальный regex по secret-ключам."""
    try:
        from api.shared import redact_text
        return redact_text(value)
    except Exception:
        return _SECRET_KEY_RE.sub('***', str(value or ''))


def redact(value):
    """Публичная redaction-строки (работает всегда, вне зависимости от privacy_mode)."""
    return _redact(value)


def redact_obj(obj):
    """Рекурсивная redaction dict/list/str: secret-ключи -> '***', строки -> redact()."""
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


def _read_state(path=None):
    """-> {'state': OK|MISSING|CORRUPT|UNKNOWN_SCHEMA, 'privacy_mode': bool, 'data': dict|None, 'error': str}."""
    path = path or STATE_PATH
    res = load_json_storage(path, SCHEMA_VERSION)
    out = {'state': res['state'], 'privacy_mode': False, 'data': None, 'error': res.get('error', '')}
    if res['state'] == 'OK':
        data = res['data']
        if isinstance(data, dict):
            out['data'] = data
            out['privacy_mode'] = bool(data.get('privacy_mode'))
        else:
            out['state'] = 'CORRUPT'
            out['error'] = 'data is not an object'
    return out


def is_enabled(path=None):
    """True — privacy_mode включён. Fail-closed: CORRUPT/UNKNOWN_SCHEMA -> True; MISSING -> False (fresh install)."""
    st = _read_state(path)
    if st['state'] == 'OK':
        return st['privacy_mode']
    if st['state'] == 'MISSING':
        return False
    return True


def status(path=None):
    """Read-only статус: {'privacy_mode', 'storage_state', 'external_calls', 'redaction', 'scope', 'updated_at', ...}."""
    st = _read_state(path)
    data = st['data'] if isinstance(st['data'], dict) else {}
    enabled = is_enabled(path)
    return {
        'privacy_mode': enabled,
        'storage_state': st['state'],
        'error': st['error'],
        'updated_at': str(data.get('updated_at') or ''),
        'note': str(data.get('note') or ''),
        'external_calls': 'blocked' if enabled else 'allowed',
        'redaction': 'on (SEC-02: api.shared.redact_text в точке исходящего запроса, всегда)',
        'scope': ['router/failover: cloud hops исключены и блокируются ДО сети',
                  'MCP external (non-loopback) отклоняется в validate_mcp_url',
                  'исходящие URL провайдеров: только loopback (failover.guarded_base_url)'],
        'state_file': path or STATE_PATH,
    }


def set_mode(enabled, note='', path=None):
    """Mutating toggle: запись envelope в state.json (atomic, fail-closed write-guard: unknown schema -> ValueError, no downgrade) + journal. -> status()."""
    path = path or STATE_PATH
    err = storage_write_guard(path, SCHEMA_VERSION)
    if err:
        raise ValueError(err)
    data = {'privacy_mode': bool(enabled), 'updated_at': _ts_now(), 'note': str(note or '')[:500]}
    with _lock:
        atomic_write_json(path, storage_envelope(OWNER, data, SCHEMA_VERSION))
    journal_append({'kind': 'mode', 'privacy_mode': bool(enabled), 'note': str(note or '')[:500]})
    return status(path)


def guard_external(kind, detail=''):
    """Fail-closed хук: privacy_mode=ON -> PrivacyBlocked ДО любого внешнего вызова. Иначе — no-op."""
    if is_enabled():
        raise PrivacyBlocked(kind, detail)


def _host_addresses(host):
    try:
        literal = ipaddress.ip_address(host)
        return [literal]
    except ValueError:
        pass
    try:
        return [ipaddress.ip_address(str(i[4][0]).split('%')[0]) for i in socket.getaddrinfo(host, None)]
    except OSError:
        return []


def check_url_external(url):
    """R-099 gate для исходящего URL: -> (ok, reason). privacy_mode=OFF -> (True, ''). ON -> только loopback (имя localhost или loopback-IP)."""
    if not is_enabled():
        return True, ''
    raw = str(url or '').strip()
    try:
        parts = urlparse(raw)
    except ValueError:
        return False, 'URL не распознан'
    host = (parts.hostname or '').lower()
    if not host:
        return False, 'URL без хоста'
    if host == 'localhost':
        return True, ''
    addresses = _host_addresses(host)
    if not addresses:
        return False, 'хост %s не резолвится' % host
    for ip in addresses:
        if not ip.is_loopback:
            return False, '%s — не loopback: privacy_mode=ON, внешний вызов запрещён (R-099, fail-closed)' % ip
    return True, ''


def journal_append(entry):
    """append-only JSONL journal data/privacy/journal.jsonl (redaction SEC-02, cap по байтам — при переполнении остаётся вторая половина)."""
    with _lock:
        os.makedirs(os.path.dirname(JOURNAL_PATH) or '.', exist_ok=True)
        row = {'ts': _ts_now()}
        row.update(redact_obj(dict(entry or {})))
        line = json.dumps(row, ensure_ascii=False, default=str)
        try:
            if os.path.exists(JOURNAL_PATH) and os.path.getsize(JOURNAL_PATH) > MAX_JOURNAL_BYTES:
                with open(JOURNAL_PATH, 'r', encoding='utf-8', errors='replace') as f:
                    lines = f.read().splitlines()
                keep = lines[len(lines) // 2:]
                with open(JOURNAL_PATH, 'w', encoding='utf-8', newline='') as f:
                    f.write('\n'.join(keep) + ('\n' if keep else ''))
        except OSError:
            pass
        with open(JOURNAL_PATH, 'a', encoding='utf-8', newline='') as f:
            f.write(line + '\n')
    return row


def journal_read(limit=50):
    try:
        limit = max(1, min(int(limit), MAX_JOURNAL_READ))
    except (TypeError, ValueError):
        limit = 50
    try:
        with open(JOURNAL_PATH, 'r', encoding='utf-8', errors='replace') as f:
            lines = [ln for ln in f.read().splitlines() if ln.strip()]
    except OSError:
        return []
    out = []
    for ln in lines[-limit:]:
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out
