# -*- coding: utf-8 -*-
"""core.rag.search — top-k поиск по косинусной близости (lane31 RAG-DOCS, §9.1 R-115, issue #161).

Read-only: индекс и state не меняются. Запрос эмбеддится той же локальной моделью, что и индекс;
скоры — cosine (векторы нормированы, но считаем честно). Пустой/отсутствующий индекс → results=[] + hint reindex.
"""
import math

DEFAULT_K = 5
MAX_K = 20


def _cosine(a, b):
    dot = na = nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return dot / (math.sqrt(na) * math.sqrt(nb))


def search_index(query, k=DEFAULT_K, index=None, embedder=None):
    """query -> {'query', 'k', 'results': [{doc, chunk, score, text}], 'index_ready', 'index', 'hint'?}."""
    from .embed import get_embedder
    from .index import get_index
    try:
        k = max(1, min(int(k or DEFAULT_K), MAX_K))
    except (TypeError, ValueError):
        k = DEFAULT_K
    index = index if index is not None else get_index()
    embedder = embedder if embedder is not None else get_embedder()
    stats = index.stats()
    data = index.data()
    if not data or not data.get('chunks'):
        return {'query': str(query or ''), 'k': k, 'results': [], 'index_ready': False,
                'index': stats, 'hint': 'POST /api/rag/reindex'}
    qvec = embedder.embed([str(query or '')])[0]
    scored = [(_cosine(qvec, ch.get('vector') or []), ch) for ch in data['chunks'] if isinstance(ch, dict)]
    scored.sort(key=lambda t: t[0], reverse=True)
    results = [{'doc': ch.get('doc', ''), 'chunk': int(ch.get('idx') or 0),
                'score': round(float(s), 6), 'text': ch.get('text', '')} for s, ch in scored[:k]]
    return {'query': str(query or ''), 'k': k, 'results': results, 'index_ready': True, 'index': stats}


def search(query, k=DEFAULT_K):
    """Модульный top-k по singleton индексу/embedder."""
    return search_index(query, k=k)
