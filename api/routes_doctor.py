# -*- coding: utf-8 -*-
"""api.routes_doctor — R-127 · OPS-01 (lane33, issue #163): read-only GET /api/doctor.

Диагностика окружения (core/doctor.py): python/node/git/ollama, порты 8080/5173, права на запись
в data/, размер dist/, диск, git-ветка, зависимости, версия. Отчёт: overall ok/warn/error +
per-check {id, name, status, detail, recommendation}. Строго read-only — без mutating-действий.
Кэш отчёта 5 с (doctor ходит в subprocess/HTTP), Cache-Control: no-store. Регистрация — api/__init__.py.
"""
import threading
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core import obs as _obs
from core.doctor import run_doctor

router = APIRouter()

_CACHE = {'ts': 0.0, 'data': None}
_LOCK = threading.Lock()
_TTL_SEC = 5.0


@router.get('/api/doctor')
def s_doctor(request: Request):
    """R-127: read-only doctor-отчёт. GET не требует Origin (не mutating)."""
    now = time.time()
    with _LOCK:
        if _CACHE['data'] is not None and (now - _CACHE['ts']) < _TTL_SEC:
            data = _CACHE['data']
        else:
            data = run_doctor()
            _CACHE['data'] = data
            _CACHE['ts'] = now
    cid = _obs.correlation_from_request(request)
    _obs.emit('api.doctor', 'read doctor report', correlation_id=cid,
              path='/api/doctor', overall=data.get('overall'))
    return JSONResponse(data, headers={'Cache-Control': 'no-store'})
