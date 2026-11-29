# -*- coding: utf-8 -*-
"""api.routes_rag — lane31 RAG-DOCS (§9.1, R-115/ECOS-02, issue #161): REST /api/rag/* — локальный RAG по docs/.

- GET  /api/rag/status   — read-only: stats индекса (data/rag/index.json) + embed-модель (cfg/registry, без network probe).
- POST /api/rag/search   — read-only по смыслу (state не меняет): body {query, k?} -> top-k чанков {doc, chunk, score, text}.
- POST /api/rag/reindex  — mutating: перестроить индекс (идемпотентно, sha256-кэш векторов; force=true — пересчитать всё).

Регистрация — append в api/__init__.py (ALL_ROUTERS); main.py монтирует все роутеры сам.
Mutating POST защищены глобальным local_origin_guard middleware (require_origin=True, SEC-01/R-014);
reindex дополнительно проверяет check_local_browser_request явно (как POST /api/md/{name} в routes_system).
Local-first (ADR-09): embeddings только локальный сервер, без внешних вызовов; при недоступности — 503 embeddings_unavailable.
Секреты не логируются (SEC-02); correlation ID — из X-Correlation-ID через core.obs.
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core import obs
from core.rag import DEFAULT_K, EmbedUnavailable, get_embedder, get_index, search_index

from .shared import GuardRejected, check_local_browser_request

router = APIRouter(prefix='/api/rag')


def ok(**payload):
    return JSONResponse({'success': True, **payload})


def err(message, code='error', status=400, **extra):
    return JSONResponse({'success': False, 'error': message, 'code': code, **extra}, status_code=status)


def _bind(request: Request):
    try:
        return obs.bind_correlation_id(obs.correlation_from_request(request))
    except Exception:
        return ''


def _emit(kind, message, level='info', cid=''):
    try:
        obs.emit(kind, message, level=level, correlation_id=cid)
    except Exception:
        pass


async def _json(request: Request):
    try:
        body = await request.json()
        return body if isinstance(body, dict) else {}
    except Exception:
        return {}


@router.get('/status')
def rag_status(request: Request):
    """R-115: read-only — stats индекса + разрезолвенная embed-модель (без network probe)."""
    cid = _bind(request)
    _emit('rag.status', 'read rag status', cid=cid)
    index = get_index()
    try:
        model = get_embedder().model(probe=False)
    except Exception:
        model = ''
    return ok(index=index.stats(), embed_model=model, embed_provider='ollama')


@router.post('/search')
async def rag_search_route(request: Request):
    """R-115: read-only поиск top-k по документации — body {query, k?} -> {results: [{doc, chunk, score, text}]}."""
    cid = _bind(request)
    body = await _json(request)
    query = str(body.get('query') or '').strip()
    if not query:
        return err('пустой query', code='query_required')
    try:
        k = int(body.get('k') or DEFAULT_K)
    except (TypeError, ValueError):
        k = DEFAULT_K
    _emit('rag.search', 'rag search k=%s' % k, cid=cid)
    try:
        res = search_index(query, k=k)
    except EmbedUnavailable as e:
        _emit('rag.search.unavailable', str(e)[:200], level='warn', cid=cid)
        return err('embeddings недоступны (локальный сервер offline, без cloud-fallback ADR-09): %s' % str(e)[:160],
                   code='embeddings_unavailable', status=503)
    except Exception as e:
        _emit('rag.search.failed', str(e)[:200], level='warn', cid=cid)
        return err(str(e)[:200], code='search_failed', status=500)
    return ok(query=res['query'], k=res['k'], results=res['results'],
              index_ready=res['index_ready'], index=res['index'], hint=res.get('hint', ''))


@router.post('/reindex')
async def rag_reindex(request: Request):
    """R-115: mutating reindex — origin-guard (глобальный middleware + явная проверка, как POST /api/md)."""
    try:
        check_local_browser_request(request, require_origin=True)
    except GuardRejected as e:
        return JSONResponse({'success': False, 'error': str(e), 'code': e.code}, status_code=e.status)
    cid = _bind(request)
    body = await _json(request)
    force = bool(body.get('force'))
    _emit('rag.reindex', 'rag reindex force=%s' % force, cid=cid)
    try:
        res = get_index().build(get_embedder(), force=force)
    except EmbedUnavailable as e:
        _emit('rag.reindex.unavailable', str(e)[:200], level='warn', cid=cid)
        return err('embeddings недоступны (локальный сервер offline): %s' % str(e)[:160],
                   code='embeddings_unavailable', status=503)
    except Exception as e:
        _emit('rag.reindex.failed', str(e)[:200], level='warn', cid=cid)
        return err(str(e)[:200], code='reindex_failed', status=500)
    try:
        obs.inc('rag.reindex.chunks', amount=int(res.get('chunks') or 0))
        obs.inc('rag.reindex.embedded', amount=int(res.get('embedded') or 0))
        obs.inc('rag.reindex.reused', amount=int(res.get('reused') or 0))
    except Exception:
        pass
    return ok(docs=res['docs'], chunks=res['chunks'], embedded=res['embedded'], reused=res['reused'],
              removed_docs=res['removed_docs'], model=res['model'], dim=res['dim'],
              duration_ms=res['duration_ms'])
