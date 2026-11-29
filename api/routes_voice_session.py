# -*- coding: utf-8 -*-
"""api.routes_voice_session — lane25 VOICE-DIALOG (issue #155, §8.4, R-084): непрерывный диалог поверх R-081..R-083.

Read-only: GET /api/voice/session/state (состояние dialog-сессии), GET /api/voice/session/wakeword (статус wake
word: enabled/available/reason/installed — строго opt-in, по умолчанию ВЫКЛ).
Mutating (POST, guard: глобальный local_origin_guard в main.py + локальная проверка как в routes_voice):
POST /api/voice/session/start {mode?, wake_word?, barge_in?, auto_continue?} → сессия + VRAM-claims
(consumer 'voice' через ResourceGovernor, R-071; отказ по VRAM → downgrade на small ASR, иначе vram_exhausted;
wakeword_unavailable — если wake word запрошен, но пакет/модель отсутствуют),
POST /api/voice/session/stop, POST /api/voice/session/push {chunk_b64?, ptt?} (PCM16 → VAD → сегмент → ASR
local_only → turn → TTS; barge-in: речь во время TTS → остановка озвучки; wake word в режиме armed),
POST /api/voice/session/interrupt {reason?} (ручной barge-in), POST /api/voice/session/playback {ended}
(клиент доложил об окончании TTS), POST /api/voice/session/config {wake_word_enabled?, threshold?, model?,
barge_in?, auto_continue?, session_timeout_sec?, idle_unload_sec?, max_turns?}.
Все ответы — JSONResponse({'success': ...}); correlation ID — из X-Correlation-ID. Аудио не покидает машину
внутри сессии (ASR local_only, R-081); cloud — только явный opt-in R-037 вне канала.
"""
import base64
import binascii

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core import obs as _obs
from core.voice import channel as _channel
from core.voice import store as _vstore
from core.voice import wakeword as _wakeword
from .shared import GuardRejected, check_local_browser_request

router = APIRouter()


def _guard(request):
    """Локальная проверка mutating-запроса (как routes_voice.s_md_post); глобальный middleware — в main.py."""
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


def _decode_chunk(chunk_b64):
    if not isinstance(chunk_b64, str) or not chunk_b64:
        return None
    try:
        return base64.b64decode(chunk_b64, validate=True)
    except (binascii.Error, ValueError):
        return False


@router.get('/api/voice/session/state')
def s_session_state(request: Request):
    """R-084 read-only: состояние dialog-сессии — active/state/mode, wake word, barge_in, speaking, turns, claims, таймауты."""
    cid = _cid(request)
    _obs.emit('api.voice.session_state', 'read session state', correlation_id=cid, path='/api/voice/session/state')
    return JSONResponse({'success': True, 'correlation_id': cid, 'session': _channel.get_session().state()})


@router.get('/api/voice/session/wakeword')
def s_session_wakeword(request: Request):
    """R-084 read-only: wake word — backend/available/reason/installed/model/threshold; opt-in (по умолчанию ВЫКЛ)."""
    cid = _cid(request)
    _obs.emit('api.voice.session_wakeword', 'read wakeword status', correlation_id=cid, path='/api/voice/session/wakeword')
    return JSONResponse({'success': True, 'correlation_id': cid, 'wakeword': _wakeword.get_wakeword().status()})


@router.post('/api/voice/session/start')
def s_session_start(payload: dict, request: Request = None):
    """R-084 mutating: старт dialog-сессии {mode='dialog'|'wake', wake_word?, barge_in?, auto_continue?} → VRAM-claims (R-071)."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    mode = str(payload.get('mode') or 'dialog')
    wake_word = payload.get('wake_word')
    wake_word = None if wake_word is None else bool(wake_word)
    barge_in = payload.get('barge_in')
    barge_in = None if barge_in is None else bool(barge_in)
    auto_continue = payload.get('auto_continue')
    auto_continue = None if auto_continue is None else bool(auto_continue)
    r = _channel.get_session().start(mode=mode, wake_word=wake_word, barge_in=barge_in, auto_continue=auto_continue)
    r['correlation_id'] = cid
    _obs.emit('api.voice.session_start', 'session start via api', correlation_id=cid, mode=mode,
              wake_word=wake_word, success=r.get('success'), code=r.get('code'))
    return JSONResponse(r)


@router.post('/api/voice/session/stop')
def s_session_stop(payload: dict, request: Request = None):
    """R-084 mutating: стоп сессии — release VRAM-claims, reset канала."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    r = _channel.get_session().stop()
    r['correlation_id'] = cid
    _obs.emit('api.voice.session_stop', 'session stop via api', correlation_id=cid)
    return JSONResponse(r)


@router.post('/api/voice/session/push')
def s_session_push(payload: dict, request: Request = None):
    """R-084 mutating: PCM16-chunk в активную сессию {chunk_b64?, ptt?} → события (incl. wake_word/barge_in), сегмент, turn (с audio_b64)."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    ptt = payload.get('ptt')
    ptt = None if ptt is None else bool(ptt)
    chunk_b64 = payload.get('chunk_b64')
    if ptt is None and (not isinstance(chunk_b64, str) or not chunk_b64):
        return JSONResponse({'success': False, 'code': 'empty_chunk',
                             'error': 'chunk_b64 обязателен (или передайте ptt=true/false)'}, status_code=400)
    chunk = b''
    if isinstance(chunk_b64, str) and chunk_b64:
        chunk = _decode_chunk(chunk_b64)
        if chunk is False:
            return JSONResponse({'success': False, 'code': 'invalid_base64',
                                 'error': 'chunk_b64 не валиден'}, status_code=400)
    res = _channel.get_session().feed(chunk, ptt=ptt)
    res['correlation_id'] = cid
    if res.get('success') is False and res.get('code') == 'session_inactive':
        return JSONResponse(res, status_code=400)
    _obs.emit('api.voice.session_push', 'session chunk via api', correlation_id=cid, bytes=len(chunk), ptt=ptt,
              barge_in=any(e.get('type') == 'barge_in' for e in (res.get('events') or [])),
              turn=bool(res.get('turn')))
    return JSONResponse(res)


@router.post('/api/voice/session/interrupt')
def s_session_interrupt(payload: dict, request: Request = None):
    """R-084 mutating: ручной barge-in {reason?} — остановка TTS/turn во время озвучки."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    reason = str(payload.get('reason') or 'user')[:60]
    r = _channel.get_session().interrupt(reason=reason)
    r['correlation_id'] = cid
    _obs.emit('api.voice.session_interrupt', 'barge-in via api', correlation_id=cid, reason=reason)
    return JSONResponse(r)


@router.post('/api/voice/session/playback')
def s_session_playback(payload: dict, request: Request = None):
    """R-084 mutating: {ended: true} — клиент доложил об окончании воспроизведения TTS (speaking -> listening/armed)."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    if not bool(payload.get('ended', True)):
        return JSONResponse({'success': False, 'code': 'invalid_payload', 'error': 'ожидалось {ended: true}'}, status_code=400)
    r = _channel.get_session().playback_ended()
    r['correlation_id'] = cid
    _obs.emit('api.voice.session_playback', 'playback ended via api', correlation_id=cid)
    return JSONResponse(r)


@router.post('/api/voice/session/config')
def s_session_config(payload: dict, request: Request = None):
    """R-084 mutating: конфиг диалога — {wake_word_enabled?, threshold?, model?, refractory_ms?, barge_in?, auto_continue?,
    session_timeout_sec?, idle_unload_sec?, max_turns?}. wake word — строго opt-in (по умолчанию ВЫКЛ)."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    patch = {'vad': {'wake_word': {}}, 'dialog': {}}
    ww_patch = patch['vad']['wake_word']
    dlg_patch = patch['dialog']
    if 'wake_word_enabled' in payload:
        ww_patch['enabled'] = bool(payload.get('wake_word_enabled'))
    if payload.get('threshold') is not None:
        try:
            thr = float(payload.get('threshold'))
        except (TypeError, ValueError):
            return JSONResponse({'success': False, 'code': 'invalid_threshold', 'error': 'threshold не число'}, status_code=400)
        if not (0.0 < thr <= 1.0):
            return JSONResponse({'success': False, 'code': 'invalid_threshold', 'error': 'threshold в (0, 1]'}, status_code=400)
        ww_patch['threshold'] = thr
    if payload.get('model'):
        ww_patch['model'] = str(payload.get('model'))[:64]
    if payload.get('refractory_ms') is not None:
        try:
            ww_patch['refractory_ms'] = max(0, int(payload.get('refractory_ms')))
        except (TypeError, ValueError):
            return JSONResponse({'success': False, 'code': 'invalid_refractory', 'error': 'refractory_ms не int'}, status_code=400)
    for key in ('barge_in', 'auto_continue'):
        if key in payload:
            dlg_patch[key] = bool(payload.get(key))
    for key in ('session_timeout_sec', 'idle_unload_sec'):
        if payload.get(key) is not None:
            try:
                val = float(payload.get(key))
            except (TypeError, ValueError):
                return JSONResponse({'success': False, 'code': 'invalid_value', 'error': '%s не число' % key}, status_code=400)
            if val <= 0:
                return JSONResponse({'success': False, 'code': 'invalid_value', 'error': '%s > 0' % key}, status_code=400)
            dlg_patch[key] = val
    if payload.get('max_turns') is not None:
        try:
            mt = int(payload.get('max_turns'))
        except (TypeError, ValueError):
            return JSONResponse({'success': False, 'code': 'invalid_value', 'error': 'max_turns не int'}, status_code=400)
        if mt < 1:
            return JSONResponse({'success': False, 'code': 'invalid_value', 'error': 'max_turns >= 1'}, status_code=400)
        dlg_patch['max_turns'] = mt
    if not ww_patch and not dlg_patch:
        return JSONResponse({'success': False, 'code': 'empty_patch',
                             'error': 'нечего менять: wake_word_enabled/threshold/model/refractory_ms/barge_in/auto_continue/session_timeout_sec/idle_unload_sec/max_turns'},
                            status_code=400)
    merged = _vstore.save_config(patch)
    redacted = _vstore.redacted_config(merged)
    session = _channel.get_session()
    session.set_options(barge_in=dlg_patch.get('barge_in'), auto_continue=dlg_patch.get('auto_continue'))
    _obs.inc('voice.session.config')
    _obs.emit('api.voice.session_config', 'session config via api', correlation_id=cid,
              wake_word_enabled=ww_patch.get('enabled'), barge_in=dlg_patch.get('barge_in'))
    _vstore.journal_append({'kind': 'session_config', 'correlation_id': cid,
                            'wake_word': ww_patch, 'dialog': dlg_patch})
    return JSONResponse({'success': True, 'correlation_id': cid,
                         'wake_word': (redacted.get('vad') or {}).get('wake_word'),
                         'dialog': redacted.get('dialog')})
