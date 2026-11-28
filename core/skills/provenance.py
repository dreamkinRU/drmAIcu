# -*- coding: utf-8 -*-
"""core.skills.provenance — MKT-02 (R-063, lane8 MKT, issue #119): provenance-цепочка пакетов навыков.

Локально, без публикации v1.0 (ADR-07). Append-only журнал аудита `data/skills/marketplace/audit.jsonl`:
каждая запись — кто (signer/key_id/author), откуда пакет (локальный source), как проверен
(alg + content hash + sha256 файлов + результат sandbox-контракта lane5).

- `record(base_dir, event)` — append JSONL (fsync), без секретов (только key_id, никогда key material).
- `tail(base_dir, n)` — последние n записей (corrupt-строки пропускаются, fail open для чтения аудита).
- `chain(base_dir, package_id=None, name=None)` — вся цепочка событий пакета (provenance).
- `provenance_record(...)` — структурированная запись who/from/how для index.json и audit.
"""
import json
import os
import threading
import time

from guards import is_link_or_reparse

AUDIT_FILE = 'audit.jsonl'
AUDIT_MAX_LINES = 5000

_lock = threading.RLock()


def audit_path(base_dir):
    return os.path.join(os.path.abspath(base_dir), 'data', 'skills', 'marketplace', AUDIT_FILE)


def record(base_dir, event):
    """Append one audit entry (JSONL + fsync). -> entry dict. Fail closed на symlink/reparse journal-файла."""
    if not isinstance(event, dict):
        raise ValueError('event must be a dict')
    entry = {'ts': time.strftime('%Y-%m-%dT%H:%M:%S')}
    entry.update(event)
    p = audit_path(base_dir)
    with _lock:
        if is_link_or_reparse(p):
            raise ValueError('audit journal is symlink/reparse point: %s' % p)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        fd = os.open(p, os.O_CREAT | os.O_WRONLY | os.O_APPEND | getattr(os, 'O_BINARY', 0), 0o600)
        try:
            with os.fdopen(fd, 'a', encoding='utf-8') as f:
                f.write(json.dumps(entry, ensure_ascii=False) + '\n')
                f.flush()
                os.fsync(f.fileno())
        except BaseException:
            raise
    _trim(base_dir)
    return entry


def _trim(base_dir):
    """Обрезка journal до AUDIT_MAX_LINES (atomic replace через tmp)."""
    p = audit_path(base_dir)
    try:
        with open(p, 'r', encoding='utf-8') as f:
            lines = f.read().splitlines()
    except OSError:
        return
    if len(lines) <= AUDIT_MAX_LINES:
        return
    keep = lines[-AUDIT_MAX_LINES:]
    tmp = p + '.tmp'
    try:
        if is_link_or_reparse(tmp):
            return
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write('\n'.join(keep) + '\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _read_all(base_dir):
    p = audit_path(base_dir)
    try:
        with open(p, 'r', encoding='utf-8') as f:
            raw = f.read()
    except OSError:
        return []
    out = []
    for ln in raw.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            e = json.loads(ln)
        except Exception:
            continue
        if isinstance(e, dict):
            out.append(e)
    return out


def tail(base_dir, n=200):
    """-> последние n audit-записей (хронологически)."""
    entries = _read_all(base_dir)
    try:
        n = max(1, min(int(n), AUDIT_MAX_LINES))
    except Exception:
        n = 200
    return entries[-n:]


def chain(base_dir, package_id=None, name=None):
    """Provenance-цепочка пакета: все события, где package_id == package_id или name == name."""
    pid = package_id if isinstance(package_id, str) and package_id else None
    nm = name if isinstance(name, str) and name else None
    if pid and '@' not in pid:
        nm = nm or pid
        pid = None
    out = []
    for e in _read_all(base_dir):
        if pid is not None and e.get('package_id') == pid:
            out.append(e)
        elif nm is not None and e.get('name') == nm and e.get('package_id') in (None, pid):
            out.append(e)
    return out


def provenance_record(package_id, name, version, signer, key_id, source, content_hash, files, alg,
                      sandbox=None, author=None):
    """Структурированная запись provenance: кто / откуда / как проверено."""
    return {
        'package_id': package_id,
        'who': {'signer': signer, 'key_id': key_id, 'author': author or ''},
        'from': str(source),
        'how': {'alg': alg, 'hash': content_hash, 'files': dict(files), 'sandbox': sandbox or ''},
        'version': version,
        'name': name,
    }
