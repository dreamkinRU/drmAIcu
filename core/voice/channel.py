# -*- coding: utf-8 -*-
"""core.voice.channel — R-081 (lane16 VOICE, issue #136, §8.4): микрофонный канал (VAD + push-to-talk) → полное локальное распознавание;
R-084 (lane25 VOICE-DIALOG, issue #155): barge-in в MicChannel + DialogSession (непрерывный диалог поверх R-081..R-083).

MicChannel: PCM16-кадры (16 кГц mono) → EnergyVAD (speech_start/speech_end, R-034) или PTT (press/release)
→ сегмент → WAV (stdlib wave) → ASR local_only=True: аудио НЕ покидает машину, никаких скрытых внешних вызовов
(cloud ASR — только явный opt-in R-037 и только вне канала). Постоянная индикация записи — state()['recording']
(gauge voice.channel.recording 0/1): true во время VAD-speech или удержания PTT.
Метрики OBS-01: voice.channel.frames / voice.channel.segments / voice.channel.ptt, gauges voice.channel.recording /
voice.channel.segment_ms. Журнал kind 'channel' (redaction SEC-02). stdlib-only на import; ASR — инъекция asr_fn.
"""
import io
import threading
import time
import wave

from core import obs as _obs
from core import providers_profile as _pp
from . import asr as _asr
from . import store as _store
from . import vad as _vad


def pcm16_to_wav(pcm, sample_rate=16000):
    """PCM16 mono little-endian -> WAV bytes (stdlib wave, без внешних зависимостей)."""
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sample_rate))
        w.writeframes(bytes(pcm or b''))
    return buf.getvalue()


def wav_duration_sec(wav_bytes, default=None):
    """Длительность WAV из заголовка (frames/framerate); default при нечитаемом заголовке."""
    try:
        with wave.open(io.BytesIO(wav_bytes), 'rb') as r:
            rate = r.getframerate() or 1
            return round(r.getnframes() / float(rate), 3)
    except Exception:
        return default


class MicChannel:
    """Микрофонный канал: feed(chunk, ptt=None, transcribe=True) → {'recording', 'mode', 'vad_state', 'ptt', 'events', 'segment'}.

    ptt=True/False — push-to-talk press/release (может идти с пустым chunk); ptt=None — VAD-режим.
    Запись: пока ptt удержан или VAD в состоянии candidate/speech; сегмент режется по speech_end / release PTT / max_segment_sec.
    """

    def __init__(self, asr_fn=None, vad=None, base_dir=None, sample_rate=16000, min_segment_ms=300, max_segment_sec=30.0):
        self._base_dir = base_dir
        self._sample_rate = int(sample_rate)
        self._min_segment_ms = int(min_segment_ms)
        self._max_segment_sec = float(max_segment_sec)
        self._asr_fn = asr_fn or (lambda audio, language: _asr.transcribe(audio, language=language, local_only=True))
        self._vad = vad if vad is not None else _vad.make_vad(base_dir=base_dir)
        self._ptt = _vad.PushToTalk()
        self._lock = threading.RLock()
        self._mode = 'vad'
        self._recording = False
        self._buffer = bytearray()
        self._segments = 0
        self._last_transcript = None
        self._speaking = False
        self._barge_in = True

    def _language(self):
        return str(_store.load_config(self._base_dir).get('language') or 'ru')[:8] or 'ru'

    def feed(self, chunk, ptt=None, transcribe=True):
        chunk = bytes(chunk or b'')
        with self._lock:
            events = []
            segment = None
            if ptt is not None:
                if bool(ptt):
                    self._mode = 'ptt'
                    self._ptt.press()
                    events.append({'type': 'ptt_on', 'ts': time.time()})
                    _obs.inc('voice.channel.ptt', state='on')
                else:
                    self._ptt.release()
                    events.append({'type': 'ptt_off', 'ts': time.time()})
                    _obs.inc('voice.channel.ptt', state='off')
            if chunk:
                _obs.inc('voice.channel.frames')
                events.extend(self._vad.feed(chunk))
            ptt_active = self._ptt.recording
            speech_start = any(e.get('type') == 'speech_start' for e in events)
            speech_end = any(e.get('type') == 'speech_end' for e in events)
            vad_speech = self._vad.state in ('candidate', 'speech')
            if self._speaking and self._barge_in and (speech_start or vad_speech or (ptt is not None and bool(ptt))):
                self._speaking = False
                events.append({'type': 'barge_in', 'ts': time.time()})
                _obs.inc('voice.channel.barge_in')
            if not self._recording and (ptt_active or vad_speech or speech_start):
                self._recording = True
                self._buffer = bytearray()
            if self._recording and chunk:
                self._buffer.extend(chunk)
            if self._recording:
                stop = False
                if ptt is not None and not bool(ptt):
                    stop = True
                elif ptt is None and speech_end:
                    stop = True
                elif (len(self._buffer) / 2.0 / self._sample_rate) >= self._max_segment_sec:
                    stop = True
                    events.append({'type': 'segment_max', 'ts': time.time()})
                if stop:
                    segment = self._finalize(transcribe=transcribe, events=events)
            recording = self._recording
            _obs.gauge('voice.channel.recording', 1 if recording else 0)
            return {
                'recording': recording,
                'mode': self._mode,
                'vad_state': self._vad.state,
                'ptt': self._ptt.recording,
                'events': events,
                'segment': segment,
            }

    def _finalize(self, transcribe=True, events=None):
        pcm = bytes(self._buffer)
        self._buffer = bytearray()
        self._recording = False
        if self._mode == 'ptt':
            self._vad.reset()
        duration_sec = len(pcm) / 2.0 / self._sample_rate
        if duration_sec * 1000 < self._min_segment_ms:
            if events is not None:
                events.append({'type': 'segment_skipped', 'ts': time.time(), 'duration_sec': round(duration_sec, 3)})
            return None
        self._segments += 1
        idx = self._segments
        wav = pcm16_to_wav(pcm, self._sample_rate)
        dur = wav_duration_sec(wav, default=round(duration_sec, 3))
        t0 = time.perf_counter()
        asr_res = None
        transcript = None
        if transcribe:
            asr_res = self._asr_fn(wav, self._language()) or {}
            if asr_res.get('success'):
                transcript = str(asr_res.get('text') or '').strip() or None
        seg_ms = round((time.perf_counter() - t0) * 1000, 1)
        _obs.inc('voice.channel.segments')
        _obs.gauge('voice.channel.segment_ms', round(dur * 1000, 1))
        _obs.emit('voice.channel', 'segment finalized', index=idx, duration_sec=dur, mode=self._mode,
                  backend=(asr_res or {}).get('backend', 'none'), local_only=True, asr_ms=seg_ms)
        self._last_transcript = transcript
        _store.journal_append({'kind': 'channel', 'index': idx, 'mode': self._mode, 'duration_sec': dur,
                               'bytes': len(wav), 'backend': (asr_res or {}).get('backend', 'none'),
                               'local_only': True, 'text': transcript or ''}, base_dir=self._base_dir)
        if events is not None:
            events.append({'type': 'segment_done', 'ts': time.time(), 'index': idx, 'duration_sec': dur})
        return {
            'index': idx,
            'mode': self._mode,
            'duration_sec': dur,
            'bytes': len(wav),
            'transcript': transcript,
            'asr': ({k: asr_res.get(k) for k in ('success', 'code', 'tier', 'model', 'backend', 'confidence', 'elapsed_ms', 'error')}
                    if asr_res is not None else None),
        }

    def state(self):
        with self._lock:
            return {
                'recording': self._recording,
                'mode': self._mode,
                'vad_state': self._vad.state,
                'ptt': self._ptt.recording,
                'segments': self._segments,
                'buffered_bytes': len(self._buffer),
                'sample_rate': self._sample_rate,
                'local_only': True,
                'cloud': 'disabled in channel (R-081: аудио не покидает машину; cloud ASR — только opt-in R-037 вне канала)',
                'last_transcript': self._last_transcript,
                'speaking': self._speaking,
                'barge_in': self._barge_in,
            }

    def set_speaking(self, flag):
        """R-084: пометить канал «говорит» (TTS) — при речи во время TTS feed() вернёт событие barge_in."""
        with self._lock:
            self._speaking = bool(flag)
        return self._speaking

    def set_barge_in(self, flag):
        with self._lock:
            self._barge_in = bool(flag)
        return self._barge_in

    @property
    def speaking(self):
        with self._lock:
            return self._speaking

    def reset(self):
        with self._lock:
            self._buffer = bytearray()
            self._recording = False
            self._segments = 0
            self._last_transcript = None
            self._speaking = False
            self._ptt.release()
            self._vad.reset()
            _obs.gauge('voice.channel.recording', 0)
            return self.state()


_CHANNEL = None
_CHANNEL_LOCK = threading.Lock()


def get_channel():
    global _CHANNEL
    with _CHANNEL_LOCK:
        if _CHANNEL is None:
            cfg = _store.load_config()
            vad_cfg = cfg.get('vad') or {}
            _CHANNEL = MicChannel(
                vad=_vad.make_vad(cfg=cfg),
                sample_rate=int(vad_cfg.get('sample_rate', 16000)),
                max_segment_sec=float((cfg.get('asr') or {}).get('max_audio_sec', 30)),
            )
        return _CHANNEL


# ---------------------------------------------------------------- R-084 dialog session (lane25, issue #155)

DIALOG_DEFAULTS = {
    'barge_in': True,
    'auto_continue': True,
    'session_timeout_sec': 30.0,
    'idle_unload_sec': 60.0,
    'max_turns': 50,
}


class DialogSession:
    """
    R-084: непрерывный диалог поверх R-081..R-083. start() → сессия (VRAM-claims consumer 'voice' через
    providers_profile.admit_local_model, R-071; ASR tier по pick_tier, при отказе по VRAM — downgrade на small,
    иначе vram_exhausted) → feed(chunk) → VAD-сегмент → ASR local_only (канал R-081) → voice turn (loop R-036)
    → TTS (R-083) → state 'speaking'; несколько реплик подряд без PTT (auto_continue, сессия с таймаутом
    молчания session_timeout_sec). barge-in: речь во время TTS (событие barge_in в MicChannel) →
    interrupt() voice loop + остановка озвучки. wake word (строго opt-in, vad.wake_word.enabled=false по
    умолчанию): state 'armed' → wake word открывает окно диалога (wake_window_until), далее как dialog.
    При простое (idle_unload_sec без speech/turn) — claims release (модели выгружаются, учёт в ResourceGovernor).
    """

    def __init__(self, channel=None, wakeword=None, loop=None, base_dir=None,
                 admit_fn=None, release_fn=None, now_fn=None):
        self._base_dir = base_dir
        self._channel = channel
        self._ww = wakeword
        self._loop = loop
        self._admit = admit_fn or _pp.admit_local_model
        self._release = release_fn or _pp.release_claim
        self._now = now_fn or time.time
        self._lock = threading.RLock()
        self._active = False
        self._sid = None
        self._seq = 0
        self._state = 'idle'
        self._mode = 'dialog'
        self._wake = False
        self._barge_in = DIALOG_DEFAULTS['barge_in']
        self._auto_continue = DIALOG_DEFAULTS['auto_continue']
        self._speaking = False
        self._turns = 0
        self._claims = []
        self._asr_tier = None
        self._started_at = None
        self._last_activity = None
        self._wake_window_until = None
        self._last_turn = None
        self._session_timeout_sec = DIALOG_DEFAULTS['session_timeout_sec']
        self._idle_unload_sec = DIALOG_DEFAULTS['idle_unload_sec']
        self._max_turns = DIALOG_DEFAULTS['max_turns']

    def _cfg(self):
        return _store.load_config(self._base_dir)

    def _ch(self):
        if self._channel is None:
            return get_channel()
        return self._channel

    def _ww_engine(self):
        if self._ww is None:
            from . import wakeword as _ww_mod
            return _ww_mod.get_wakeword()
        return self._ww

    def _ww_status(self):
        try:
            st = self._ww_engine().status()
        except Exception as e:
            st = {'enabled': False, 'available': False, 'reason': str(e)[:120]}
        st = dict(st or {})
        st['active'] = bool(self._active and self._wake)
        return st

    def _load_dialog_cfg(self):
        cfg = self._cfg()
        dlg = cfg.get('dialog') or {}
        ww_cfg = ((cfg.get('vad') or {}).get('wake_word') or {})
        self._session_timeout_sec = float(dlg.get('session_timeout_sec', DIALOG_DEFAULTS['session_timeout_sec']))
        self._idle_unload_sec = float(dlg.get('idle_unload_sec', DIALOG_DEFAULTS['idle_unload_sec']))
        self._max_turns = int(dlg.get('max_turns', DIALOG_DEFAULTS['max_turns']))
        return dlg, ww_cfg

    def start(self, mode='dialog', wake_word=None, barge_in=None, auto_continue=None):
        with self._lock:
            dlg, ww_cfg = self._load_dialog_cfg()
            barge_in = bool(dlg.get('barge_in', DIALOG_DEFAULTS['barge_in'])) if barge_in is None else bool(barge_in)
            auto_continue = bool(dlg.get('auto_continue', DIALOG_DEFAULTS['auto_continue'])) if auto_continue is None else bool(auto_continue)
            wake = bool(ww_cfg.get('enabled', False)) if wake_word is None else bool(wake_word)
            if mode not in ('dialog', 'wake'):
                return {'success': False, 'code': 'invalid_mode', 'error': 'mode: dialog|wake'}
            if mode == 'wake':
                wake = True
            if self._active:
                return {'success': True, 'already_active': True, 'session': self.state()}
            ww_status = self._ww_status()
            if wake and not ww_status.get('available'):
                return {'success': False, 'code': 'wakeword_unavailable',
                        'error': 'wake word недоступен: %s' % ww_status.get('reason', 'unknown'),
                        'wakeword': ww_status, 'session': self.state()}
            cfg = self._cfg()
            tier = _asr.pick_tier(resources=_obs.sample_resources(), cfg=cfg)
            asr_claim = self._admit('voice', _asr.TIERS[tier]['vram_gb'], model=_asr.TIERS[tier]['model'])
            if not asr_claim.get('ok') and asr_claim.get('reason') == 'vram' and tier != 'small':
                tier = 'small'
                asr_claim = self._admit('voice', _asr.TIERS['small']['vram_gb'], model=_asr.TIERS['small']['model'])
            if not asr_claim.get('ok'):
                return {'success': False, 'code': 'vram_exhausted',
                        'error': 'VRAM-claim отклонён (consumer=voice): %s' % (asr_claim.get('error') or asr_claim.get('reason') or 'vram'),
                        'asr_tier': tier, 'session': self.state()}
            claims = [asr_claim.get('claim_id')] if asr_claim.get('claim_id') else []
            ww_model = ww_status.get('model') or 'hey_jarvis'
            if wake:
                ww_claim = self._admit('voice', float(ww_status.get('vram_gb') or 0.05), model='wakeword:%s' % ww_model)
                if not ww_claim.get('ok'):
                    for cid in claims:
                        self._release(cid)
                    return {'success': False, 'code': 'vram_exhausted',
                            'error': 'VRAM-claim wakeword отклонён: %s' % (ww_claim.get('error') or ww_claim.get('reason') or 'vram'),
                            'session': self.state()}
                if ww_claim.get('claim_id'):
                    claims.append(ww_claim['claim_id'])
            self._seq += 1
            self._sid = 'dlg-%d' % self._seq
            self._active = True
            self._mode = mode
            self._wake = wake
            self._barge_in = barge_in
            self._auto_continue = auto_continue
            self._speaking = False
            self._turns = 0
            self._claims = claims
            self._asr_tier = tier
            self._last_turn = None
            now = self._now()
            self._started_at = now
            self._last_activity = now
            self._state = 'armed' if wake else 'listening'
            self._wake_window_until = (now + self._session_timeout_sec) if wake else None
            ch = self._ch()
            ch.set_barge_in(barge_in)
            ch.reset()
            try:
                self._ww_engine().reset()
            except Exception:
                pass
            _obs.inc('voice.session.starts', mode=mode, wake='on' if wake else 'off')
            _store.journal_append({'kind': 'session', 'action': 'start', 'session_id': self._sid, 'mode': mode,
                                   'wake_word': wake, 'barge_in': barge_in, 'auto_continue': auto_continue,
                                   'asr_tier': tier, 'claims': claims}, base_dir=self._base_dir)
            return {'success': True, 'session': self.state(), 'claims': list(claims), 'asr_tier': tier}

    def stop(self):
        with self._lock:
            events = []
            res = self._stop_locked(events, reason='manual')
            res['events'] = events
            return res

    def _stop_locked(self, events, reason='manual'):
        if not self._active:
            return {'success': True, 'already_stopped': True, 'session': self.state()}
        for cid in self._claims:
            try:
                self._release(cid)
            except Exception:
                pass
        self._claims = []
        ch = self._ch()
        ch.set_speaking(False)
        ch.reset()
        sid, turns = self._sid, self._turns
        self._active = False
        self._state = 'idle'
        self._speaking = False
        self._wake_window_until = None
        _obs.inc('voice.session.stops', reason=reason)
        _obs.gauge('voice.session.speaking', 0)
        _store.journal_append({'kind': 'session', 'action': 'stop', 'reason': reason, 'session_id': sid,
                               'turns': turns}, base_dir=self._base_dir)
        return {'success': True, 'session': self.state()}

    def _dialog_open(self, now):
        return self._wake_window_until is not None and now < self._wake_window_until

    def _maybe_timeouts(self, now, events):
        if not self._active:
            return
        if now - (self._last_activity or now) > self._idle_unload_sec:
            events.append({'type': 'idle_unload', 'ts': now, 'idle_unload_sec': self._idle_unload_sec})
            _obs.inc('voice.session.idle_unload')
            self._stop_locked(events, reason='idle_unload')
            return
        if self._state == 'listening' and now - (self._last_activity or now) > self._session_timeout_sec:
            if self._wake:
                self._state = 'armed'
                self._wake_window_until = None
                events.append({'type': 'wake_window_expired', 'ts': now, 'session_timeout_sec': self._session_timeout_sec})
                _obs.inc('voice.session.rearm')
            else:
                events.append({'type': 'session_timeout', 'ts': now, 'session_timeout_sec': self._session_timeout_sec})
                self._stop_locked(events, reason='session_timeout')

    def _loop_interrupt(self):
        try:
            loop = self._loop
            if loop is None:
                from . import loop as _loop_mod
                loop = _loop_mod.get_loop()
            loop.interrupt()
        except Exception as e:
            _obs.emit('voice.session', 'loop interrupt failed', level='warning', error=str(e)[:120])

    def _run_turn(self, text, events):
        from . import loop as _loop_mod
        loop = self._loop or _loop_mod.get_loop()
        turn = loop.run_turn(text, synthesize=True)
        self._turns += 1
        self._last_activity = self._now()
        ok = bool(turn.get('success'))
        self._last_turn = {
            'transcript': text,
            'intent': turn.get('intent'),
            'capability': turn.get('capability'),
            'confirmation_required': bool(turn.get('confirmation_required')),
            'answer': turn.get('answer'),
            'has_audio': bool(turn.get('audio_b64')),
            'e2e_ms': turn.get('e2e_ms'),
        }
        _obs.inc('voice.session.turns')
        _store.journal_append({'kind': 'session_turn', 'session_id': self._sid, 'turns': self._turns,
                               'heard': text, 'intent': turn.get('intent'), 'capability': turn.get('capability'),
                               'confirmation_required': bool(turn.get('confirmation_required')),
                               'answer': turn.get('answer'), 'e2e_ms': turn.get('e2e_ms')},
                              base_dir=self._base_dir)
        if ok:
            events.append({'type': 'turn_done', 'ts': self._now(), 'turns': self._turns, 'e2e_ms': turn.get('e2e_ms')})
            if turn.get('audio_b64'):
                self._speaking = True
                self._ch().set_speaking(True)
                self._state = 'speaking'
                _obs.gauge('voice.session.speaking', 1)
            else:
                self._after_speech(events)
        else:
            events.append({'type': 'turn_failed', 'ts': self._now(), 'error': str(turn.get('error') or '')[:200]})
            self._after_speech(events)
        if self._active and self._turns >= self._max_turns:
            events.append({'type': 'max_turns', 'ts': self._now(), 'max_turns': self._max_turns})
            self._stop_locked(events, reason='max_turns')
        return {'success': ok, 'transcript': text, 'intent': turn.get('intent'), 'capability': turn.get('capability'),
                'confirmation_required': bool(turn.get('confirmation_required')), 'answer': turn.get('answer'),
                'audio_b64': turn.get('audio_b64'), 'e2e_ms': turn.get('e2e_ms'), 'error': turn.get('error')}

    def _after_speech(self, events):
        now = self._now()
        if self._wake:
            self._state = 'listening' if self._dialog_open(now) else 'armed'
            if self._state == 'armed':
                self._wake_window_until = None
        elif self._auto_continue:
            self._state = 'listening'
        else:
            self._stop_locked(events, reason='turn_done_no_autocontinue')

    def feed(self, chunk=b'', ptt=None):
        with self._lock:
            events = []
            now = self._now()
            if not self._active:
                return {'success': False, 'code': 'session_inactive',
                        'error': 'нет активной dialog-сессии (POST /api/voice/session/start)',
                        'session': self.state(), 'events': events}
            self._maybe_timeouts(now, events)
            if not self._active:
                return {'success': True, 'session': self.state(), 'events': events, 'segment': None,
                        'turn': None, 'recording': False, 'vad_state': None}
            chunk = bytes(chunk or b'')
            if self._state == 'armed':
                ww_events = []
                try:
                    ww_events = self._ww_engine().feed(chunk, enabled=True)
                except Exception as e:
                    ww_events = [{'type': 'wakeword_error', 'ts': now, 'error': str(e)[:120]}]
                events.extend(ww_events)
                if any(e.get('type') == 'wake_word' for e in ww_events):
                    self._state = 'listening'
                    self._wake_window_until = now + self._session_timeout_sec
                    self._last_activity = now
                    events.append({'type': 'dialog_open', 'ts': now, 'wake_window_sec': self._session_timeout_sec})
                else:
                    return {'success': True, 'session': self.state(), 'events': events, 'segment': None,
                            'turn': None, 'recording': False, 'vad_state': None}
            res = self._ch().feed(chunk, ptt=ptt, transcribe=True)
            events.extend(res.get('events') or [])
            if any(e.get('type') == 'speech_start' for e in events):
                self._last_activity = now
            if any(e.get('type') == 'barge_in' for e in events) and self._speaking:
                self._speaking = False
                self._loop_interrupt()
                _obs.inc('voice.session.barge_in')
                _obs.gauge('voice.session.speaking', 0)
                _store.journal_append({'kind': 'session', 'action': 'barge_in', 'session_id': self._sid,
                                       'turns': self._turns}, base_dir=self._base_dir)
                self._state = 'listening' if self._dialog_open(now) else ('armed' if self._wake else 'listening')
                if self._wake and self._state == 'armed':
                    self._wake_window_until = None
            segment = res.get('segment')
            turn = None
            if segment is not None:
                self._last_activity = now
                text = segment.get('transcript')
                if text:
                    turn = self._run_turn(text, events)
                else:
                    events.append({'type': 'asr_empty', 'ts': now, 'index': segment.get('index')})
            return {'success': True, 'session': self.state(), 'events': events, 'segment': segment,
                    'turn': turn, 'recording': res.get('recording'), 'vad_state': res.get('vad_state')}

    def interrupt(self, reason='user'):
        """Barge-in вручную: остановить TTS/turn (событие barge_in, loop.interrupt())."""
        with self._lock:
            events = []
            if self._active and self._speaking:
                self._speaking = False
                self._ch().set_speaking(False)
                self._loop_interrupt()
                _obs.inc('voice.session.barge_in')
                _obs.gauge('voice.session.speaking', 0)
                now = self._now()
                events.append({'type': 'barge_in', 'ts': now, 'reason': reason})
                _store.journal_append({'kind': 'session', 'action': 'barge_in', 'reason': reason,
                                       'session_id': self._sid, 'turns': self._turns}, base_dir=self._base_dir)
                self._state = 'listening' if self._dialog_open(now) else ('armed' if self._wake else 'listening')
                if self._wake and self._state == 'armed':
                    self._wake_window_until = None
            return {'success': True, 'session': self.state(), 'events': events}

    def playback_ended(self):
        """Клиент доложил об окончании воспроизведения TTS: speaking -> listening/armed."""
        with self._lock:
            events = []
            now = self._now()
            if self._active and self._state == 'speaking':
                self._speaking = False
                self._ch().set_speaking(False)
                _obs.gauge('voice.session.speaking', 0)
                events.append({'type': 'playback_ended', 'ts': now})
                self._after_speech(events)
            return {'success': True, 'session': self.state(), 'events': events}

    def set_options(self, barge_in=None, auto_continue=None):
        with self._lock:
            if barge_in is not None:
                self._barge_in = bool(barge_in)
                self._ch().set_barge_in(self._barge_in)
            if auto_continue is not None:
                self._auto_continue = bool(auto_continue)
            return self.state()

    def state(self):
        with self._lock:
            ch_state = self._ch().state()
            return {
                'active': self._active,
                'session_id': self._sid,
                'state': self._state,
                'mode': self._mode,
                'wake_word': self._ww_status(),
                'barge_in': self._barge_in,
                'auto_continue': self._auto_continue,
                'speaking': self._speaking,
                'recording': ch_state.get('recording'),
                'vad_state': ch_state.get('vad_state'),
                'turns': self._turns,
                'segments': ch_state.get('segments'),
                'claims': list(self._claims),
                'asr_tier': self._asr_tier,
                'started_at': self._started_at,
                'last_activity': self._last_activity,
                'session_timeout_sec': self._session_timeout_sec,
                'idle_unload_sec': self._idle_unload_sec,
                'max_turns': self._max_turns,
                'wake_window_until': self._wake_window_until,
                'last_turn': self._last_turn,
                'local_only': True,
            }


_SESSION = None
_SESSION_LOCK = threading.Lock()


def get_session():
    global _SESSION
    with _SESSION_LOCK:
        if _SESSION is None:
            _SESSION = DialogSession()
        return _SESSION
