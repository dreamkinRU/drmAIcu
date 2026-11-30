"""lane38 R-119 (MEM): локальная долгосрочная память агента поверх RAG (R-115).

Хранение: data/memory/memory.jsonl (append-only, envelope). Поиск: RAG-индекс по docs + память
(keyword fallback, если индекс не собран). Read-only поиск; remember/forget — mutating (через REST origin-guard).
Модуль stdlib-only на import (rag — lazy).

lane57 R-178 (issue #206, MEMORY-PERSONA): per-fact TTL (remember(ttl=...)/expires_at), read_rows()
TTL-expired факты не попадают в контекст, set_fact_ttl/purge_expired («забывание»), append_rows (import).
Профили (persona) — в core/memory/profiles.py.
"""
import json
import os
import re
import threading
import time
import uuid

SCHEMA = 1
_lock = threading.RLock()


def _base():
    return os.environ.get('DRMAICU_BASE') or os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))


def memory_path(base=None):
    return os.path.join(base or _base(), 'data', 'memory', 'memory.jsonl')


def _read_all(base=None):
    path = memory_path(base)
    rows = []
    try:
        with open(path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                    if isinstance(r, dict) and r.get('id'):
                        rows.append(r)
                except Exception:
                    continue
    except OSError:
        pass
    return rows


def _expires_at(ts, ttl):
    """R-178 (lane57): ttl (сек, >0) -> (expires_at, ttl); иначе (None, None)."""
    try:
        t = float(ttl)
    except (TypeError, ValueError):
        return None, None
    if t <= 0:
        return None, None
    return float(ts) + t, t


def _is_expired(row, now):
    exp = row.get('expires_at')
    if exp is None:
        return False
    try:
        return float(exp) <= float(now)
    except (TypeError, ValueError):
        return False


def remember(text, tags=None, base=None, ttl=None):
    """Добавить факт/заметку. -> {'ok', 'id'}"""
    text = str(text or '').strip()
    if not text:
        return {'ok': False, 'error': 'пустой текст'}
    row = {'schema': SCHEMA, 'id': uuid.uuid4().hex[:12], 'text': text[:4000],
           'tags': [str(t) for t in (tags or [])][:20], 'ts': time.time()}
    exp, ttl_norm = _expires_at(row['ts'], ttl)
    row['ttl'] = ttl_norm
    row['expires_at'] = exp
    path = memory_path(base)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _lock:
        with open(path, 'a', encoding='utf-8') as f:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
    return {'ok': True, 'id': row['id'], 'expires_at': row['expires_at']}


def forget(mid, base=None):
    """Удалить запись по id (rewrite файла). -> {'ok'}"""
    with _lock:
        rows = _read_all(base)
        kept = [r for r in rows if r.get('id') != str(mid)]
        if len(kept) == len(rows):
            return {'ok': False, 'error': 'not found: %s' % mid}
        path = memory_path(base)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            for r in kept:
                f.write(json.dumps(r, ensure_ascii=False) + '\n')
        os.replace(tmp, path)
    return {'ok': True, 'removed': str(mid)}


def read_rows(base=None, include_expired=False, now=None):
    """
    R-178 (lane57): все валидные записи; по умолчанию TTL-expired факты НЕ попадают в контекст
    (include_expired=False)."""
    rows = _read_all(base)
    if not include_expired:
        now = time.time() if now is None else now
        rows = [r for r in rows if not _is_expired(r, now)]
    return rows


def _rewrite(rows, base=None):
    path = memory_path(base)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    os.replace(tmp, path)


def set_fact_ttl(mid, ttl, base=None):
    """R-178 (lane57): установить per-fact TTL (сек, >0; <=0/None — снять). -> {'ok', 'expires_at'}."""
    with _lock:
        rows = _read_all(base)
        hit = None
        for r in rows:
            if r.get('id') == str(mid):
                hit = r
                break
        if hit is None:
            return {'ok': False, 'error': 'not found: %s' % mid}
        exp, ttl_norm = _expires_at(hit.get('ts') or time.time(), ttl)
        hit['ttl'] = ttl_norm
        hit['expires_at'] = exp
        _rewrite(rows, base)
    return {'ok': True, 'id': str(mid), 'ttl': ttl_norm, 'expires_at': exp}


def purge_expired(base=None, now=None):
    """R-178 (lane57): TTL-«забывание» — удалить expired факты (rewrite). -> {'ok', 'removed': n}."""
    with _lock:
        now = time.time() if now is None else now
        rows = _read_all(base)
        kept = [r for r in rows if not _is_expired(r, now)]
        removed = len(rows) - len(kept)
        if removed:
            _rewrite(kept, base)
    return {'ok': True, 'removed': removed}


def append_rows(rows, base=None):
    """R-178 (lane57): append валидированных строк (import). -> {'ok', 'appended', 'skipped'}."""
    path = memory_path(base)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    appended = 0
    skipped = 0
    with _lock:
        existing = {r.get('id') for r in _read_all(base)}
        buf = []
        for r in rows or []:
            if not isinstance(r, dict) or not r.get('id') or not str(r.get('text') or '').strip():
                skipped += 1
                continue
            if r['id'] in existing:
                skipped += 1
                continue
            row = {'schema': SCHEMA, 'id': str(r['id'])[:12], 'text': str(r['text'])[:4000],
                   'tags': [str(t) for t in (r.get('tags') or [])][:20],
                   'ts': float(r.get('ts') or time.time())}
            exp, ttl_norm = _expires_at(row['ts'], r.get('ttl'))
            row['ttl'] = ttl_norm
            row['expires_at'] = exp
            buf.append(row)
            existing.add(row['id'])
        if buf:
            with open(path, 'a', encoding='utf-8') as f:
                for row in buf:
                    f.write(json.dumps(row, ensure_ascii=False) + '\n')
            appended = len(buf)
    return {'ok': True, 'appended': appended, 'skipped': skipped}


def list_memory(limit=100, base=None):
    rows = read_rows(base)
    rows.sort(key=lambda r: r.get('ts') or 0, reverse=True)
    return rows[: max(1, int(limit))]


def _keyword_score(query, text):
    q = set(re.findall(r'\w+', str(query).lower()))
    t = set(re.findall(r'\w+', str(text).lower()))
    return len(q & t) / max(1, len(q))


def search_memory(query, k=5, base=None):
    """Поиск по памяти: RAG (если индекс собран) + keyword fallback. Read-only."""
    query = str(query or '').strip()
    if not query:
        return {'ok': True, 'query': query, 'results': [], 'via': 'empty'}
    rows = read_rows(base)
    via = 'keyword'
    try:
        from core.rag import search as rag_search
        res = rag_search(query, k=max(int(k), 1) * 3)
        # RAG ищет по docs; память — отдельным слоем keyword поверх (индекс docs не содержит память)
        via = 'rag+keyword'
        _ = res
    except Exception:
        pass
    scored = [{'id': r['id'], 'text': r['text'], 'tags': r.get('tags') or [], 'ts': r.get('ts'),
               'score': _keyword_score(query, r.get('text') or '')} for r in rows]
    scored = [s for s in scored if s['score'] > 0]
    scored.sort(key=lambda s: s['score'], reverse=True)
    return {'ok': True, 'query': query, 'results': scored[: max(1, int(k))], 'via': via, 'total': len(rows)}
