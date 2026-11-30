# -*- coding: utf-8 -*-
"""api.routes_voice_bench — lane56 WAVE-9 (issue #205, §9.4 R-177 VOICE-QUALITY): REST voice-bench (RU-bench).

Read-only (без guard): GET /api/voice/bench — статус локальных моделей, пороги (WER ≤ 0.06, TTS p95 ≤ 800 ms),
reference-фразы, история запусков (envelope data/voice/bench/history.json), load_error.
Mutating: POST /api/voice/bench/run — origin-guard (SEC-01, как routes_voice_local._guard: check_local_browser_request
require_origin + глобальный middleware в main.py); без confirmation (R-146 — запись только в свою историю bench).
body: {tier?, voice?, limit?}. Запуск — только локальные модели (lazy; грузит модели/камертон). Нет моделей →
503 {'code': 'local_model_missing', 'status': 'unavailable'} (fail-closed, bench не падает). Превышение порогов →
alerts в entry + gauges voice.bench.asr_wer / voice.bench.tts_p95_ms → /api/obs/alerts (R-123).
Регистрация — одна строка в api/__init__.py (ALL_ROUTERS, append). Все ответы — JSONResponse({'success': ...}).
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core import obs as _obs
from core.voice import asr as _asr
from core.voice import bench as _bench
from .shared import GuardRejected, check_local_browser_request

router = APIRouter()


def _guard(request):
    """Локальная проверка mutating-запроса (как routes_voice_local._guard); глобальный middleware — в main.py."""
    if request is not None:
        try:
            check_local_browser_request(request, require_origin=True)
        except GuardRejected as e:
            return JSONResponse({'success': False, 'error': str(e), 'code': e.code}, status_code=e.status)
    return None


def _cid(request):
    cid = _obs.correlation_from_request(request)
    _obs.bind_correlation_id(cid)
    return cid


@router.get('/api/voice/bench')
def s_voice_bench(request: Request):
    """Read-only: статус моделей (ok|unavailable), пороги, фразы, история bench, latest."""
    cid = _cid(request)
    _obs.emit('api.voice.bench', 'read voice bench', correlation_id=cid, path='/api/voice/bench')
    return JSONResponse({'success': True, 'correlation_id': cid, **_bench.bench_view()})


@router.post('/api/voice/bench/run')
def s_voice_bench_run(payload: dict, request: Request = None):
    """Mutating (origin-guard): прогон RU-bench на локальных моделях. body: {tier?, voice?, limit?}.

    unknown tier → 400; нет локальных моделей → 503 local_model_missing (status UNAVAILABLE); иначе 200 + entry
    (ok/alerts/alerts-список; превышение порогов видно в /api/obs/alerts через метрики voice.bench.*)."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    body = payload or {}
    tier = str(body.get('tier') or '').strip() or None
    if tier is not None and tier not in _asr.TIERS:
        return JSONResponse({'success': False, 'code': 'unknown_tier', 'tier': tier,
                             'known_tiers': list(_asr.TIERS),
                             'error': 'неизвестный tier %r (есть: %s)' % (tier, list(_asr.TIERS))}, status_code=400)
    voice = str(body.get('voice') or '').strip() or None
    entry = _bench.run_bench(tier=tier, voice=voice, limit=body.get('limit'))
    entry['correlation_id'] = cid
    _obs.emit('api.voice.bench.run', 'voice bench run via api', correlation_id=cid,
              ok=bool(entry.get('ok')), result=entry.get('status'), code=entry.get('code') or '',
              alerts=len(entry.get('alerts') or []))
    if entry.get('code') == 'local_model_missing':
        return JSONResponse({'success': False, 'status': 'unavailable', 'code': 'local_model_missing',
                             'error': entry.get('error', ''), 'entry': entry}, status_code=503)
    return JSONResponse({'success': bool(entry.get('ok')), 'status': entry.get('status'), 'entry': entry})
