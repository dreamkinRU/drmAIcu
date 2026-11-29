# -*- coding: utf-8 -*-
"""lane37 R-117 (LOCAL): REST единого health локальных движков. Read-only GET; мутирующих нет."""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix='/api/local')


def _cfg():
    try:
        from api.shared import load_cfg
        return load_cfg()
    except Exception:
        return {}


@router.get('/health')
def local_health(request: Request, timeout: float = 1.5):
    """R-117 read-only: probe всех локальных провайдеров (ollama/llamacpp/lmstudio/bionic/strata) → агрегат."""
    from core.local import local_health_all
    try:
        timeout = max(0.2, min(float(timeout), 5.0))
    except (TypeError, ValueError):
        timeout = 1.5
    h = local_health_all(_cfg(), timeout=timeout)
    return JSONResponse({'success': True, **h})


@router.get('/recommendations')
def local_recommendations(request: Request):
    """R-117 read-only: эвристические рекомендации по локальным движкам."""
    from core.local import local_health_all, local_recommendations
    h = local_health_all(_cfg())
    return JSONResponse({'success': True, 'health': h, 'recommendations': local_recommendations(h)})
