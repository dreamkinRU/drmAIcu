# -*- coding: utf-8 -*-
"""api.routes_voice — lane3 VOICE (issue #102, R-033..R-037) + lane16 VOICE (issue #136, §8.4: R-080/R-081/R-083): local-first.

Read-only: GET /api/voice/status, /api/voice/models, /api/voice/metrics, /api/voice/journal,
GET /api/voice/audit (R-080 матрица «модель → поддержка» + рекомендации), GET /api/voice/voices (R-083 TTS-статус),
GET /api/voice/channel/state (R-081 микрофонный канал: индикация записи, local_only).
Mutating (POST, guard: глобальный local_origin_guard в main.py + локальная проверка как в
routes_system): /api/voice/transcribe (ASR), /api/voice/synthesize (TTS), /api/voice/turn
(voice loop через Capability Gateway R-018), /api/voice/cloud-consent (R-037 opt-in, по умолчанию ВЫКЛ),
POST /api/voice/audit/run (R-080 бенчмарк, сэмплы только локально), POST /api/voice/channel/push|reset (R-081),
POST /api/voice/tts/config (R-083 voice/speed/enabled/speak_answers).
Lane24 VOICE-INTENT (§8.4, R-082, issue #154): POST /api/voice/intent/parse (read-only dry-run:
текст -> intent+entities -> capability, ничего не выполняет) + POST /api/voice/intent/run (mutating,
origin-guard + parse -> Capability Gateway, WRITE -> confirmation_required; unknown intent -> fail-closed clarify).
Все ответы — JSONResponse({'success': ...}); метрики RAM/VRAM и voice.* — в core/obs (OBS-01),
correlation ID — из X-Correlation-ID.
"""
import base64
import binascii

import os

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .shared import BASE
from core import obs as _obs
from core.voice import asr as _asr
from core.voice import channel as _channel
from core.voice import intent as _intent
from core.voice import loop as _loop
from core.voice import stt_audit as _stt_audit
from core.voice import store as _vstore
from core.voice import tts as _tts
from core.voice import vad as _vad
from .shared import GuardRejected, check_local_browser_request

router = APIRouter()

_VOICE_CM = None


def _voice_cm():
    """Wave 19: single-use confirmation tokens (TTL 15 мин)."""
    global _VOICE_CM
    if _VOICE_CM is None:
        from core.plugins.confirmations import ConfirmationManager
        _VOICE_CM = ConfirmationManager(path=os.path.join(BASE, 'data', 'voice', 'confirmations.json'))
    return _VOICE_CM


def _require_token(body, operation, params):
    from core.plugins.confirmations import ConfirmationError
    if not isinstance(body, dict):
        body = {}
    token = body.get('confirmation_token')
    cm = _voice_cm()
    if not token:
        item = cm.create('api', operation, params, 'WRITE', 'default')
        return None, JSONResponse({'success': False, 'code': 'confirmation_required', 'operation': operation,
                                    'confirmation_id': item.get('id'), 'ttl_sec': item.get('expires_in'),
                                    'params': params}, status_code=409)
    try:
        cm.consume(token, 'api', operation, 'WRITE', 'default', params)
    except ConfirmationError as e:
        return None, JSONResponse({'success': False, 'code': 'confirmation_invalid', 'error': str(e)}, status_code=403)
    return True, None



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


@router.get('/api/voice/domain/status')
def s_voice_domain_status(request: Request):
    """lane44 R-124+R-134 (issue #190): единый read-only доменный статус voice — backends/tiers, loop + e2e p50/p95, канал push-to-talk, consent, метрики voice.*, ресурсы. Только метаданные, audio не логируется."""
    cid = _cid(request)
    from core.voice.domain import voice_domain_status
    _obs.emit('api.voice.domain_status', 'read voice domain status', correlation_id=cid, path='/api/voice/domain/status')
    return JSONResponse({'success': True, 'correlation_id': cid, **voice_domain_status()})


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
    language = 'ru'  # RU-only (решение владельца, §12.3 п.2): язык из payload игнорируется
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


@router.get('/api/voice/audit')
def s_voice_audit(request: Request):
    """R-080 read-only: аудит локального STT — матрица «модель → поддержка» (ru/WER/VRAM/latency), runtime (backend/VRAM/installed), рекомендации + последний сохранённый отчёт (data/voice/stt_audit.json)."""
    cid = _cid(request)
    report = _stt_audit.audit()
    _obs.emit('api.voice.audit', 'read stt audit', correlation_id=cid, path='/api/voice/audit')
    return JSONResponse({'success': True, 'correlation_id': cid, 'audit': report, 'last_report': _stt_audit.load_report()})


def _manager_transcribe(tier, audio, language):
    """Бенчмарк R-080 через локальный ASR manager, local_only=True: сэмплы не уходят в облако."""
    return _asr.get_manager().transcribe(audio, language=language, tier=tier, local_only=True)


@router.post('/api/voice/audit/run')
def s_voice_audit_run(payload: dict, request: Request = None):
    """R-080 mutating: запустить аудит STT. benchmark=true + samples[{audio_b64, reference?, duration_sec?}] → замеры WER/latency p50/p95/RTF по tier'ам (только локально). Отчёт → data/voice/stt_audit.json + journal."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    benchmark = bool(payload.get('benchmark'))
    raw_samples = payload.get('samples') if isinstance(payload.get('samples'), list) else []
    tiers = payload.get('tiers') if isinstance(payload.get('tiers'), list) else None
    language = 'ru'  # RU-only (§12.3 п.2)
    samples = []
    for s in raw_samples[:20]:
        if not isinstance(s, dict):
            continue
        try:
            audio = base64.b64decode(s.get('audio_b64') or '', validate=True)
        except (binascii.Error, ValueError):
            return JSONResponse({'success': False, 'code': 'invalid_base64',
                                 'error': 'samples[].audio_b64 не валиден'}, status_code=400)
        if not audio:
            continue
        dur = s.get('duration_sec')
        try:
            dur = float(dur) if dur is not None else None
        except (TypeError, ValueError):
            dur = None
        samples.append({'audio': audio, 'reference': str(s.get('reference') or ''), 'duration_sec': dur})
    report = _stt_audit.run_audit(samples=samples or None, tiers=tiers, transcribe_fn=_manager_transcribe,
                                  language=language, benchmark=benchmark and bool(samples))
    report['correlation_id'] = cid
    _obs.emit('api.voice.audit_run', 'stt audit run via api', correlation_id=cid,
              benchmark=report.get('benchmarks') is not None,
              tiers=sorted((report.get('benchmarks') or {}).get('tiers', {}).keys()))
    return JSONResponse({'success': True, 'correlation_id': cid, 'report': report})


@router.get('/api/voice/voices')
def s_voice_voices(request: Request):
    """R-083 read-only: TTS-статус — enabled/voice/speed (clamp min/max) + каталог голосов с installed-флагами."""
    cid = _cid(request)
    _obs.emit('api.voice.voices', 'read tts voices', correlation_id=cid, path='/api/voice/voices')
    return JSONResponse({'success': True, 'correlation_id': cid, 'tts': _tts.get_engine().status()})


@router.post('/api/voice/tts/config')
def s_voice_tts_config(payload: dict, request: Request = None):
    """R-083 mutating: настройка локального TTS-ответа — {voice?, speed?, enabled?, speak_answers?}. voice валидируется по каталогу, speed клампится min/max; speak_answers → loop.synthesize_answers (озвучка ответа агента)."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    cfg = _vstore.load_config()
    tts_cfg = cfg.get('tts') or {}
    patch = {'tts': {}}
    if 'enabled' in payload:
        patch['tts']['enabled'] = bool(payload.get('enabled'))
    if payload.get('voice') is not None:
        voice = str(payload.get('voice'))
        known = [v.get('id') for v in _tts.get_engine().list_voices()]
        if known and voice not in known:
            return JSONResponse({'success': False, 'code': 'unknown_voice',
                                 'error': 'unknown voice %r (есть: %s)' % (voice, ', '.join(known))}, status_code=400)
        patch['tts']['voice'] = voice
    if payload.get('speed') is not None:
        try:
            spd = float(payload.get('speed'))
        except (TypeError, ValueError):
            return JSONResponse({'success': False, 'code': 'invalid_speed', 'error': 'speed не число'}, status_code=400)
        spd = max(float(tts_cfg.get('min_speed', 0.5)), min(float(tts_cfg.get('max_speed', 2.0)), spd))
        patch['tts']['speed'] = round(spd, 3)
    if 'speak_answers' in payload:
        patch['loop'] = {'synthesize_answers': bool(payload.get('speak_answers'))}
    if not any(patch.get(k) for k in ('tts', 'loop')):
        return JSONResponse({'success': False, 'code': 'empty_patch',
                             'error': 'нечего менять: voice/speed/enabled/speak_answers'}, status_code=400)
    merged = _vstore.save_config(patch)
    redacted = _vstore.redacted_config(merged)
    _obs.inc('voice.tts.config')
    _obs.emit('api.voice.tts_config', 'tts config via api', correlation_id=cid,
              voice=(redacted.get('tts') or {}).get('voice'), speed=(redacted.get('tts') or {}).get('speed'),
              enabled=(redacted.get('tts') or {}).get('enabled'))
    _vstore.journal_append({'kind': 'tts_config', 'correlation_id': cid,
                            'tts': {k: (redacted.get('tts') or {}).get(k) for k in ('enabled', 'voice', 'speed')},
                            'loop': {'synthesize_answers': (redacted.get('loop') or {}).get('synthesize_answers')}})
    return JSONResponse({'success': True, 'correlation_id': cid,
                         'tts': redacted.get('tts'), 'loop': redacted.get('loop')})


@router.get('/api/voice/channel/state')
def s_voice_channel_state(request: Request):
    """R-081 read-only: состояние микрофонного канала — recording (индикация записи), mode, vad_state, ptt, segments, local_only."""
    cid = _cid(request)
    _obs.emit('api.voice.channel_state', 'read channel state', correlation_id=cid, path='/api/voice/channel/state')
    return JSONResponse({'success': True, 'correlation_id': cid, 'channel': _channel.get_channel().state()})


@router.post('/api/voice/channel/push')
def s_voice_channel_push(payload: dict, request: Request = None):
    """R-081 mutating: PCM16-кадр микрофона {chunk_b64, ptt?, transcribe?} → VAD/PTT → сегмент → ASR local_only (аудио не уходит в облако). chunk_b64 может быть пустым при наличии ptt (press/release)."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    ptt = payload.get('ptt')
    ptt = None if ptt is None else bool(ptt)
    transcribe = payload.get('transcribe')
    transcribe = True if transcribe is None else bool(transcribe)
    chunk_b64 = payload.get('chunk_b64')
    if ptt is None and (not isinstance(chunk_b64, str) or not chunk_b64):
        return JSONResponse({'success': False, 'code': 'empty_chunk',
                             'error': 'chunk_b64 обязателен (или передайте ptt=true/false)'}, status_code=400)
    chunk = b''
    if isinstance(chunk_b64, str) and chunk_b64:
        try:
            chunk = base64.b64decode(chunk_b64, validate=True)
        except (binascii.Error, ValueError) as e:
            return JSONResponse({'success': False, 'code': 'invalid_base64',
                                 'error': 'chunk_b64 не валиден: %s' % e}, status_code=400)
    res = _channel.get_channel().feed(chunk, ptt=ptt, transcribe=transcribe)
    _obs.emit('api.voice.channel_push', 'mic chunk via api', correlation_id=cid, bytes=len(chunk), ptt=ptt,
              recording=res.get('recording'), segment=bool(res.get('segment')))
    return JSONResponse({'success': True, 'correlation_id': cid, 'channel': _channel.get_channel().state(),
                         'events': res.get('events'), 'segment': res.get('segment'),
                         'recording': res.get('recording'), 'vad_state': res.get('vad_state')})


@router.post('/api/voice/channel/reset')
def s_voice_channel_reset(payload: dict, request: Request = None):
    """R-081 mutating: сброс микрофонного канала (буфер, VAD, PTT, счётчик сегментов)."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    ok, err = _require_token(payload, 'voice.channel.reset', {})
    if err is not None:
        return err
    cid = _cid(request)
    st = _channel.get_channel().reset()
    _obs.emit('api.voice.channel_reset', 'channel reset via api', correlation_id=cid)
    return JSONResponse({'success': True, 'correlation_id': cid, 'channel': st})


@router.post('/api/voice/cloud-consent')
def s_voice_cloud_consent(payload: dict, request: Request = None):
    """R-037: явное согласие на cloud ASR fallback (opt-in, по умолчанию ВЫКЛ). Запись в journal + OBS."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    ok, err = _require_token(payload, 'voice.cloud-consent', {'enabled': bool((payload or {}).get('enabled'))})
    if err is not None:
        return err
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


@router.post('/api/voice/intent/parse')
def s_voice_intent_parse(payload: dict, request: Request = None):
    """R-082 read-only dry-run: {text, source?} -> parsed intent {ok, intent, entities, confidence, capability,
    level, params, requires_confirmation, clarify, model, parser, parse_ms, correlation_id}. Ничего не выполняет;
    fail-closed: unknown intent -> ok=False + clarify. Парсинг — локальная модель task=chat (ADR-09)."""
    cid = _cid(request)
    text = payload.get('text')
    if not isinstance(text, str) or not text.strip():
        return JSONResponse({'success': False, 'code': 'empty_text', 'error': 'text обязателен'}, status_code=400)
    source = str(payload.get('source') or 'text')[:16]
    parsed = _intent.get_parser().parse(text, source=source, correlation_id=cid)
    _obs.emit('api.voice.intent_parse', 'intent parse dry-run via api', correlation_id=cid,
              intent=parsed.get('intent'), capability=parsed.get('capability'), parser=parsed.get('parser'),
              ok=parsed.get('ok'))
    return JSONResponse({'success': True, 'correlation_id': cid, 'parsed': parsed})


@router.post('/api/voice/intent/run')
def s_voice_intent_run(payload: dict, request: Request = None):
    """R-082 mutating (origin-guard): {text | parsed, confirmation_token?, source?} -> parse -> Capability Gateway
    (R-018; WRITE/CRITICAL -> confirmation_required с single-use token, как R-087). Fail-closed: unknown intent ->
    success=False code=unknown_intent + clarify, без вызова Gateway."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    parser = _intent.get_parser()
    pre = payload.get('parsed')
    if isinstance(pre, dict) and pre.get('intent'):
        parsed = pre
        parsed.setdefault('correlation_id', cid)
    else:
        text = payload.get('text')
        if not isinstance(text, str) or not text.strip():
            return JSONResponse({'success': False, 'code': 'empty_text',
                                 'error': 'text (или parsed) обязателен'}, status_code=400)
        parsed = parser.parse(text, source=str(payload.get('source') or 'text')[:16], correlation_id=cid)
    r = parser.run(parsed, confirmation_token=payload.get('confirmation_token') or None, correlation_id=cid)
    r['parsed'] = parsed
    _obs.emit('api.voice.intent_run', 'intent run via api', correlation_id=cid,
              intent=r.get('intent'), capability=r.get('capability'), code=r.get('code'),
              confirmation_required=r.get('confirmation_required'))
    return JSONResponse(r)
