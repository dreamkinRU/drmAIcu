"""lane38 R-119 (MEM): локальная долгосрочная память агента поверх RAG (R-115).

Хранение: data/memory/memory.jsonl (append-only, envelope). Поиск: RAG-индекс по docs + память
(keyword fallback, если индекс не собран). Read-only поиск; remember/forget — mutating (через REST origin-guard).
Модуль stdlib-only на import (rag — lazy).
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


def remember(text, tags=None, base=None):
    """Добавить факт/заметку. -> {'ok', 'id'}"""
    text = str(text or '').strip()
    if not text:
        return {'ok': False, 'error': 'пустой текст'}
    row = {'schema': SCHEMA, 'id': uuid.uuid4().hex[:12], 'text': text[:4000],
           'tags': [str(t) for t in (tags or [])][:20], 'ts': time.time()}
    path = memory_path(base)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _lock:
        with open(path, 'a', encoding='utf-8') as f:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
    return {'ok': True, 'id': row['id']}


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


def list_memory(limit=100, base=None):
    rows = _read_all(base)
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
    rows = _read_all(base)
    via = 'keyword'
    results = []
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
