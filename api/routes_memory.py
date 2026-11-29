# -*- coding: utf-8 -*-
"""lane38 R-119 (MEM): REST локальной памяти агента. GET read-only; POST mutating (origin-guard в main.py)."""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix='/api/memory')


@router.get('/list')
def memory_list(request: Request, limit: int = 100):
    from core.memory import list_memory
    try:
        limit = max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        limit = 100
    return JSONResponse({'success': True, 'items': list_memory(limit=limit)})


@router.get('/search')
def memory_search(request: Request, q: str = '', k: int = 5):
    from core.memory import search_memory
    try:
        k = max(1, min(int(k), 50))
    except (TypeError, ValueError):
        k = 5
    return JSONResponse({'success': True, **search_memory(q, k=k)})


@router.post('/remember')
async def memory_remember(request: Request):
    """R-119 mutating: добавить факт/заметку {text, tags?} (origin-guard)."""
    from core.memory import remember
    body = await request.json()
    r = remember(body.get('text', ''), tags=body.get('tags') or [])
    return JSONResponse({'success': bool(r.get('ok')), **r}, status_code=200 if r.get('ok') else 400)


@router.post('/forget')
async def memory_forget(request: Request):
    """R-119 mutating: удалить запись {id} (origin-guard)."""
    from core.memory import forget
    body = await request.json()
    r = forget(body.get('id', ''))
    return JSONResponse({'success': bool(r.get('ok')), **r}, status_code=200 if r.get('ok') else 404)
