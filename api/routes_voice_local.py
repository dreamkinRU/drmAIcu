# -*- coding: utf-8 -*-
"""api.routes_voice_local — lane27 OFFLINE-VOICE (issue #157, §9.1 R-107/R-108): локальные voice-модели и провайдеры `local:`.

Read-only: GET /api/voice/local/status (backends: faster-whisper/piper/huggingface_hub, модели каталога + installed,
прогресс скачиваний, RAM/VRAM, зарегистрированные провайдеры local:*, redacted-конфиг asr/tts),
GET /api/voice/local/models (каталог data/voice/models.json + installed/bytes/path в data/voice/models/).
Mutating (POST, guard: check_local_browser_request require_origin как в routes_voice + глобальный
local_origin_guard в main.py): POST /api/voice/local/download {kind: asr|tts|wakeword, id} — скачать модель в
data/voice/models/ (gitignored, НЕ в git) через huggingface_hub (asr) или HTTPS по URL каталога (tts/wakeword,
SSRF-gate guards.validate_url), с прогрессом (local_models.progress_snapshot) + journal kind 'local_model' +
OBS voice.local.download. Регистрация — одна строка в api/__init__.py (ALL_ROUTERS, append).
Все ответы — JSONResponse({'success': ...}); correlation ID — из X-Correlation-ID (OBS-01).
"""
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core import obs as _obs
from core.voice import asr as _asr
from core.voice import asr_local as _asr_local
from core.voice import local_models as _lm
from core.voice import store as _vstore
from core.voice import tts as _tts
from core.voice import tts_local as _tts_local
from .shared import GuardRejected, check_local_browser_request

router = APIRouter()


def _guard(request):
    """Локальная проверка mutating-запроса (как routes_voice._guard); глобальный middleware — в main.py."""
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


@router.get('/api/voice/local/status')
def s_voice_local_status(request: Request):
    """Read-only: backends (lazy-probe), модели + installed, прогресс скачиваний, RAM/VRAM, провайдеры local:*."""
    cid = _cid(request)
    cfg = _vstore.load_config()
    asr_installed = _asr_local.installed_tiers()
    tts_installed = _tts_local.installed_voices()
    _obs.emit('api.voice.local.status', 'read local voice status', correlation_id=cid, path='/api/voice/local/status')
    return JSONResponse({
        'success': True,
        'correlation_id': cid,
        'backends': {
            'asr_faster_whisper': _asr.backend_available(),
            'tts_piper': _tts.backend_available('piper'),
            'huggingface_hub': _lm.hub_available(),
        },
        'providers': {
            'asr': ['local:' + t for t in asr_installed],
            'tts': ['local:piper'] if tts_installed else [],
            'tts_voices': [{'id': v, 'installed': True} for v in tts_installed],
        },
        'models': _lm.list_models(),
        'progress': _lm.progress_snapshot(),
        'resources': _obs.sample_resources(),
        'config': _vstore.redacted_config({'asr': cfg.get('asr'), 'tts': cfg.get('tts')}),
    })


@router.get('/api/voice/local/models')
def s_voice_local_models(request: Request):
    """Read-only: каталог моделей (data/voice/models.json) + installed/bytes/path (stat data/voice/models/, без бинарников)."""
    cid = _cid(request)
    _obs.emit('api.voice.local.models', 'read local voice models', correlation_id=cid, path='/api/voice/local/models')
    return JSONResponse({
        'success': True,
        'correlation_id': cid,
        'catalog': _vstore.load_catalog(),
        'models': _lm.list_models(),
    })


@router.post('/api/voice/local/download')
def s_voice_local_download(payload: dict, request: Request = None):
    """Mutating (origin-guard): скачать модель {kind: asr|tts|wakeword, id} в data/voice/models/ (gitignored).

    kind/id валидируются по каталогу models.json; ASR — huggingface_hub.snapshot_download(repo_id),
    TTS/wakeword — HTTPS по url/config_url (SSRF-gate validate_url). Прогресс — в local_models.progress_snapshot(),
    journal kind 'local_model', OBS voice.local.download (kind, result) + gauge voice.local.last_download_ms."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    kind = str(payload.get('kind') or '').strip()
    mid = str(payload.get('id') or '').strip()
    if kind not in _lm.KINDS:
        return JSONResponse({'success': False, 'code': 'bad_kind', 'kind': kind,
                             'error': 'неизвестный kind: %r (ожидается %s)' % (kind, list(_lm.KINDS))}, status_code=400)
    if not mid:
        return JSONResponse({'success': False, 'code': 'empty_id', 'error': 'id обязателен'}, status_code=400)
    if _lm.find_entry(kind, mid) is None:
        known = [e['id'] for e in _lm.catalog_entries(kind)]
        return JSONResponse({'success': False, 'code': 'unknown_model', 'kind': kind, 'id': mid,
                             'error': 'модель не в каталоге: %s/%s (есть: %s)' % (kind, mid, ', '.join(known))},
                            status_code=400)
    t0 = time.perf_counter()
    res = _lm.download(kind, mid)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    res['correlation_id'] = cid
    result_label = 'ok' if res.get('success') and res.get('downloaded') else ('cached' if res.get('success') else (res.get('code') or 'error'))
    _obs.inc('voice.local.download', kind=kind, result=result_label)
    _obs.gauge('voice.local.last_download_ms', elapsed_ms)
    if res.get('bytes'):
        _obs.gauge('voice.local.last_download_bytes', int(res['bytes']))
    _obs.emit('api.voice.local.download', 'local model download via api', correlation_id=cid,
              model_kind=kind, model_id=mid, success=bool(res.get('success')), code=res.get('code'),
              bytes=res.get('bytes') or 0, elapsed_ms=elapsed_ms)
    _vstore.journal_append({'kind': 'local_model', 'correlation_id': cid, 'action': 'download',
                            'model_kind': kind, 'model_id': mid, 'success': bool(res.get('success')),
                            'code': res.get('code'), 'bytes': res.get('bytes') or 0,
                            'backend': res.get('backend'), 'elapsed_ms': elapsed_ms})
    if res.get('success'):
        return JSONResponse(res)
    code = res.get('code')
    status = 400 if code in ('unknown_model', 'bad_kind', 'bad_name') else 502
    return JSONResponse(res, status_code=status)
