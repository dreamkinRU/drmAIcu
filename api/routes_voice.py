# -*- coding: utf-8 -*-
"""api.routes_voice — lane3 VOICE (issue #102, R-033..R-037): голосовой интерфейс, local-first.

Read-only: GET /api/voice/status, /api/voice/models, /api/voice/metrics, /api/voice/journal.
Mutating (POST, guard: глобальный local_origin_guard в main.py + локальная проверка как в
routes_system): /api/voice/transcribe (ASR), /api/voice/synthesize (TTS), /api/voice/turn
(voice loop через Capability Gateway R-018), /api/voice/cloud-consent (R-037 opt-in, по умолчанию ВЫКЛ).
Все ответы — JSONResponse({'success': ...}); метрики RAM/VRAM и voice.* — в core/obs (OBS-01),
correlation ID — из X-Correlation-ID.
"""
import base64
import binascii

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core import obs as _obs
from core.voice import asr as _asr
from core.voice import loop as _loop
from core.voice import store as _vstore
from core.voice import tts as _tts
from core.voice import vad as _vad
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


def _decode_audio(audio_b64):
    if not isinstance(audio_b64, str) or not audio_b64:
        return None, JSONResponse({'success': False, 'code': 'empty_audio',
                                   'error': 'audio_b64 обязателен'}, status_code=400)
    try:
        return base64.b64decode(audio_b64, validate=True), None
    except (binascii.Error, ValueError) as e:
        return None, JSONResponse({'success': False, 'code': 'invalid_base64',
                                   'error': 'audio_b64 не валиден: %s' % e}, status_code=400)


@router.get('/api/voice/status')
def s_voice_status(request: Request):
    """Read-only: backends (lazy-probe, без загрузки моделей), конфиг (redacted), cloud-consent, ресурсы RAM/VRAM."""
    cid = _cid(request)
    backends = {
        'asr_faster_whisper': _asr.backend_available(),
        'tts_piper': _tts.backend_available('piper'),
        'tts_kokoro': _tts.backend_available('kokoro'),
        'wakeword_openwakeword': _vad.wakeword_available(),
    }
    cfg = _vstore.load_config()
    consent = _vstore.get_consent()
    _obs.emit('api.voice.status', 'read voice status', correlation_id=cid, path='/api/voice/status')
    return JSONResponse({
        'success': True,
        'correlation_id': cid,
        'backends': backends,
        'config': _vstore.redacted_config(cfg),
        'consent': consent,
        'resources': _obs.sample_resources(),
        'tiers': _asr.TIERS,
    })


@router.get('/api/voice/models')
def s_voice_models(request: Request):
    """Read-only: каталог моделей (data/voice/models.json) + флаг installed по файлам в data/voice/models/."""
    cid = _cid(request)
    _obs.emit('api.voice.models', 'read voice models', correlation_id=cid, path='/api/voice/models')
    return JSONResponse({
        'success': True,
        'correlation_id': cid,
        'catalog': _vstore.load_catalog(),
        'models': _vstore.installed_models(),
    })


@router.get('/api/voice/metrics')
def s_voice_metrics(request: Request, limit: int = 100):
    """Read-only: voice.* counters/gauges из OBS-01 + последние voice-события + ресурсы RAM/VRAM."""
    cid = _cid(request)
    snap = _obs.snapshot_metrics()
    counters = {k: v for k, v in snap.get('counters', {}).items() if k.startswith('voice.')}
    gauges = {k: v for k, v in snap.get('gauges', {}).items() if k.startswith('voice.')}
    events = _obs.query(limit=limit, search='voice')
    _obs.emit('api.voice.metrics', 'read voice metrics', correlation_id=cid, path='/api/voice/metrics')
    return JSONResponse({
        'success': True,
        'correlation_id': cid,
        'counters': counters,
        'gauges': gauges,
        'events': events,
        'resources': snap.get('resources'),
        'targets': {'asr_wer_max': 0.12, 'tts_p95_ms_max': 800, 'voice_e2e_p50_ms_max': 1500},
    })


@router.get('/api/voice/journal')
def s_voice_journal(request: Request, limit: int = 50):
    """Read-only: journal «что услышано/сказал» (data/voice/journal.jsonl, уже redacted при записи)."""
    cid = _cid(request)
    _obs.emit('api.voice.journal', 'read voice journal', correlation_id=cid, path='/api/voice/journal')
    return JSONResponse({'success': True, 'correlation_id': cid, 'journal': _vstore.journal_read(limit=limit)})


@router.post('/api/voice/transcribe')
def s_voice_transcribe(payload: dict, request: Request = None):
    """R-033/R-037: ASR audio (base64 wav) -> текст. Локально (tiers + eviction); cloud — только при consent."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    audio, err = _decode_audio(payload.get('audio_b64'))
    if err is not None:
        return err
    language = str(payload.get('language') or 'ru')[:8] or 'ru'
    tier = str(payload.get('tier') or '') or None
    duration = payload.get('duration_sec')
    try:
        duration = float(duration) if duration is not None else None
    except (TypeError, ValueError):
        duration = None
    r = _asr.get_manager().transcribe(audio, language=language, tier=tier, duration_sec=duration)
    r['correlation_id'] = cid
    _obs.emit('api.voice.transcribe', 'asr via api', correlation_id=cid,
              backend=r.get('backend'), tier=r.get('tier'), chars=len(r.get('text') or ''))
    return JSONResponse(r)


@router.post('/api/voice/synthesize')
def s_voice_synthesize(payload: dict, request: Request = None):
    """R-035: TTS text -> wav (base64). Локально, без сети; voice/speed валидируются."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    text = payload.get('text')
    if not isinstance(text, str) or not text.strip():
        return JSONResponse({'success': False, 'code': 'empty_text', 'error': 'text обязателен'}, status_code=400)
    r = _tts.get_engine().synthesize(text, voice=payload.get('voice') or None,
                                     speed=payload.get('speed'))
    r['correlation_id'] = cid
    _obs.emit('api.voice.synthesize', 'tts via api', correlation_id=cid, voice=r.get('voice'),
              chars=len(text), elapsed_ms=r.get('elapsed_ms'))
    return JSONResponse(r)


@router.post('/api/voice/turn')
def s_voice_turn(payload: dict, request: Request = None):
    """R-036: один voice-turn: text -> intent -> Capability Gateway (R-018; WRITE -> confirmation_required) -> TTS-ответ."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    text = payload.get('text')
    if not isinstance(text, str) or not text.strip():
        return JSONResponse({'success': False, 'code': 'empty_text', 'error': 'text обязателен'}, status_code=400)
    synthesize = payload.get('synthesize')
    synthesize = None if synthesize is None else bool(synthesize)
    r = _loop.get_loop().run_turn(text, confirmation_token=payload.get('confirmation_token') or None,
                                  synthesize=synthesize)
    if r.get('success'):
        r['correlation_id'] = r.get('correlation_id') or cid
    _obs.emit('api.voice.turn', 'voice turn via api', correlation_id=cid,
              intent=r.get('intent'), capability=r.get('capability'),
              confirmation_required=r.get('confirmation_required'), e2e_ms=r.get('e2e_ms'))
    return JSONResponse(r)


@router.post('/api/voice/cloud-consent')
def s_voice_cloud_consent(payload: dict, request: Request = None):
    """R-037: явное согласие на cloud ASR fallback (opt-in, по умолчанию ВЫКЛ). Запись в journal + OBS."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    enabled = bool(payload.get('enabled'))
    note = str(payload.get('note') or '')[:500]
    consent = _vstore.set_consent(enabled, note)
    _obs.inc('voice.cloud_consent', amount=1, enabled='on' if enabled else 'off')
    _obs.emit('voice.cloud_consent', 'cloud ASR consent %s' % ('ON' if enabled else 'OFF'),
              level='warning' if enabled else 'info', correlation_id=cid, enabled=enabled, note=note)
    _vstore.journal_append({'kind': 'consent', 'correlation_id': cid,
                            'cloud_asr_enabled': enabled, 'note': note})
    return JSONResponse({'success': True, 'correlation_id': cid, 'consent': consent})
