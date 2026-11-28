# -*- coding: utf-8 -*-
"""api.routes_screen — lane4 SCREEN-CAP (issue #106, R-046/R-047): захват экрана + локальная vision + OCR, local-first.

Read-only: GET /api/screen/status, /api/screen/models, /api/screen/metrics, /api/screen/journal,
/api/screen/shots (метаданные кэша), /api/screen/shot (последний скриншот, image/png).
Mutating (POST, guard: глобальный local_origin_guard в main.py + локальная проверка как в routes_system):
/api/screen/capture, /api/screen/describe (vision), /api/screen/ocr. Все ответы — JSONResponse({'success': ...});
метрики RAM/VRAM и screen.* — в core/obs (OBS-01), correlation ID — из X-Correlation-ID.
"""
import base64
import binascii

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from core import obs as _obs
from core.screen import capture as _capture
from core.screen import ocr as _ocr
from core.screen import vision as _vision
from core.screen import load_catalog, load_config, redacted_config, journal_read, installed_models
from .shared import GuardRejected, check_local_browser_request

router = APIRouter()


def _guard(request):
    """Локальная проверка mutating-запроса (как routes_system.s_md_post); глобальный middleware — в main.py."""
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


def _decode_png(png_b64):
    if not isinstance(png_b64, str) or not png_b64:
        return None, JSONResponse({'success': False, 'code': 'empty_png',
                                   'error': 'png_b64 обязателен'}, status_code=400)
    try:
        return base64.b64decode(png_b64, validate=True), None
    except (binascii.Error, ValueError) as e:
        return None, JSONResponse({'success': False, 'code': 'invalid_base64',
                                   'error': 'png_b64 не валиден: %s' % e}, status_code=400)


@router.get('/api/screen/status')
def s_screen_status(request: Request):
    """Read-only: backends (lazy-probe, без захвата/загрузки моделей), конфиг (redacted), ресурсы RAM/VRAM, tiers."""
    cid = _cid(request)
    backends = dict(_capture.backends_available())
    backends['tesseract'] = _ocr.engine_available('tesseract')
    backends['paddleocr'] = _ocr.engine_available('paddleocr')
    backends['ollama_vision_models'] = _vision.ollama_models()
    cfg = load_config()
    _obs.emit('api.screen.status', 'read screen status', correlation_id=cid, path='/api/screen/status')
    return JSONResponse({
        'success': True,
        'correlation_id': cid,
        'backends': backends,
        'config': redacted_config(cfg),
        'resources': _obs.sample_resources(),
        'vision_tiers': _vision.VISION_TIERS,
        'ocr_engines': list(_ocr.OCR_ENGINES),
    })


@router.get('/api/screen/models')
def s_screen_models(request: Request):
    """Read-only: каталог моделей (data/screen/models.json) + флаги installed (файлы + /api/tags Ollama)."""
    cid = _cid(request)
    _obs.emit('api.screen.models', 'read screen models', correlation_id=cid, path='/api/screen/models')
    return JSONResponse({
        'success': True,
        'correlation_id': cid,
        'catalog': load_catalog(),
        'models': installed_models(),
    })


@router.get('/api/screen/metrics')
def s_screen_metrics(request: Request, limit: int = 100):
    """Read-only: screen.* counters/gauges из OBS-01 + последние screen-события + ресурсы RAM/VRAM + targets."""
    cid = _cid(request)
    snap = _obs.snapshot_metrics()
    counters = {k: v for k, v in snap.get('counters', {}).items() if k.startswith('screen.')}
    gauges = {k: v for k, v in snap.get('gauges', {}).items() if k.startswith('screen.')}
    events = _obs.query(limit=limit, search='screen')
    _obs.emit('api.screen.metrics', 'read screen metrics', correlation_id=cid, path='/api/screen/metrics')
    return JSONResponse({
        'success': True,
        'correlation_id': cid,
        'counters': counters,
        'gauges': gauges,
        'events': events,
        'resources': snap.get('resources'),
        'targets': {'vram_budget_utilization_max': 0.85, 'ocr_cer_max_ru_en': 0.10},
    })


@router.get('/api/screen/journal')
def s_screen_journal(request: Request, limit: int = 50):
    """Read-only: journal «что захватили/описали/распознали» (data/screen/journal.jsonl, уже redacted при записи)."""
    cid = _cid(request)
    _obs.emit('api.screen.journal', 'read screen journal', correlation_id=cid, path='/api/screen/journal')
    return JSONResponse({'success': True, 'correlation_id': cid, 'journal': journal_read(limit=limit)})


@router.get('/api/screen/shots')
def s_screen_shots(request: Request):
    """Read-only: метаданные кэшированных скриншотов data/screen/shots (новые сверху)."""
    cid = _cid(request)
    _obs.emit('api.screen.shots', 'list cached shots', correlation_id=cid, path='/api/screen/shots')
    return JSONResponse({'success': True, 'correlation_id': cid, 'shots': _capture.list_shots()})


@router.get('/api/screen/shot')
def s_screen_shot(request: Request):
    """Read-only: последний кэшированный скриншот как image/png (404 если кэш пуст)."""
    cid = _cid(request)
    path = _capture.latest_shot_path()
    if not path:
        return JSONResponse({'success': False, 'code': 'no_shots', 'error': 'кэш скриншотов пуст'}, status_code=404)
    try:
        with open(path, 'rb') as f:
            data = f.read()
    except OSError as e:
        return JSONResponse({'success': False, 'code': 'shot_read_failed', 'error': str(e)[:120]}, status_code=500)
    _obs.emit('api.screen.shot', 'serve latest shot', correlation_id=cid, path='/api/screen/shot', file=path)
    return Response(content=data, media_type='image/png',
                    headers={'X-Correlation-ID': cid, 'Cache-Control': 'no-store'})


@router.post('/api/screen/capture')
def s_screen_capture(request: Request, payload: dict):
    """R-046: захват экрана (кэш в data/screen/shots). Body: {monitor?, cache?} -> мета + png_b64."""
    cid = _cid(request)
    rej = _guard(request)
    if rej is not None:
        return rej
    payload = payload if isinstance(payload, dict) else {}
    monitor = payload.get('monitor', 0)
    cache = bool(payload.get('cache', True))
    try:
        result = _capture.capture(monitor=monitor, cache=cache)
    except _capture.CaptureUnavailable as e:
        _obs.emit('api.screen.capture', 'capture unavailable', level='error', correlation_id=cid, error=str(e)[:120])
        return JSONResponse({'success': False, 'code': 'capture_unavailable', 'error': str(e)[:200],
                             'correlation_id': cid}, status_code=503)
    _obs.emit('api.screen.capture', 'captured via api', correlation_id=cid,
              backend=result['backend'], width=result['width'], height=result['height'])
    return JSONResponse({
        'success': True, 'correlation_id': cid,
        'png_b64': base64.b64encode(result['png']).decode('ascii'),
        'width': result['width'], 'height': result['height'], 'at': result['at'],
        'monitor': result['monitor'], 'backend': result['backend'],
        'bytes': result['bytes'], 'cache_path': result['cache_path'],
    })


@router.post('/api/screen/describe')
def s_screen_describe(request: Request, payload: dict):
    """R-046: vision-описание UI. Body: {prompt, model?, png_b64?, monitor?} — без png_b64 берётся свежий скриншот."""
    cid = _cid(request)
    rej = _guard(request)
    if rej is not None:
        return rej
    payload = payload if isinstance(payload, dict) else {}
    prompt = str(payload.get('prompt') or '').strip()
    if not prompt:
        return JSONResponse({'success': False, 'code': 'empty_prompt', 'error': 'prompt обязателен',
                             'correlation_id': cid}, status_code=400)
    model = payload.get('model') or None
    png = None
    shot = None
    if payload.get('png_b64'):
        png, err = _decode_png(payload.get('png_b64'))
        if err is not None:
            return err
    else:
        try:
            shot = _capture.capture(monitor=payload.get('monitor', 0), cache=True)
            png = shot['png']
        except _capture.CaptureUnavailable as e:
            return JSONResponse({'success': False, 'code': 'capture_unavailable', 'error': str(e)[:200],
                                 'correlation_id': cid}, status_code=503)
    try:
        result = _vision.describe(png, prompt, model=model)
    except _vision.VisionUnavailable as e:
        _obs.emit('api.screen.describe', 'vision unavailable', level='error', correlation_id=cid, error=str(e)[:120])
        return JSONResponse({'success': False, 'code': 'vision_unavailable', 'error': str(e)[:300],
                             'correlation_id': cid}, status_code=503)
    _obs.emit('api.screen.describe', 'described via api', correlation_id=cid, model=result['model'],
              elements=len(result['elements']))
    return JSONResponse({
        'success': True, 'correlation_id': cid,
        'text': result['text'], 'elements': result['elements'], 'model': result['model'],
        'vram_mb': result['vram_mb'], 'tier': result.get('tier'), 'elapsed_ms': result.get('elapsed_ms'),
        'shot': ({'width': shot['width'], 'height': shot['height'], 'at': shot['at'],
                  'cache_path': shot['cache_path']} if shot else None),
    })


@router.post('/api/screen/ocr')
def s_screen_ocr(request: Request, payload: dict):
    """R-047: OCR экрана (Tesseract -> PaddleOCR). Body: {png_b64?, langs?, monitor?, engine?} — без png_b64 свежий скриншот."""
    cid = _cid(request)
    rej = _guard(request)
    if rej is not None:
        return rej
    payload = payload if isinstance(payload, dict) else {}
    png = None
    shot = None
    if payload.get('png_b64'):
        png, err = _decode_png(payload.get('png_b64'))
        if err is not None:
            return err
    else:
        try:
            shot = _capture.capture(monitor=payload.get('monitor', 0), cache=True)
            png = shot['png']
        except _capture.CaptureUnavailable as e:
            return JSONResponse({'success': False, 'code': 'capture_unavailable', 'error': str(e)[:200],
                                 'correlation_id': cid}, status_code=503)
    try:
        result = _ocr.ocr(png, langs=payload.get('langs') or None, engine=payload.get('engine') or None)
    except _ocr.OcrUnavailable as e:
        _obs.emit('api.screen.ocr', 'ocr unavailable', level='error', correlation_id=cid, error=str(e)[:120])
        return JSONResponse({'success': False, 'code': 'ocr_unavailable', 'error': str(e)[:300],
                             'correlation_id': cid}, status_code=503)
    _obs.emit('api.screen.ocr', 'ocr via api', correlation_id=cid, engine=result['engine'], chars=len(result['text']))
    return JSONResponse({
        'success': True, 'correlation_id': cid,
        'text': result['text'], 'engine': result['engine'], 'boxes': result['boxes'],
        'langs': result.get('langs'), 'words': result.get('words'), 'elapsed_ms': result.get('elapsed_ms'),
        'shot': ({'width': shot['width'], 'height': shot['height'], 'at': shot['at'],
                  'cache_path': shot['cache_path']} if shot else None),
    })
