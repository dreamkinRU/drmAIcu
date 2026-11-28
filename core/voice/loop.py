# -*- coding: utf-8 -*-
"""core.voice.loop — R-036: voice activity loop.

Цикл: речь -> ASR (R-033) -> intent -> структурированное действие ЧЕРЕЗ Capability Gateway
(R-018: engine.execute_capability; WRITE/CRITICAL -> confirmation_required, явное подтверждение
single-use token) -> TTS-ответ (R-035). Метрика voice e2e p50 (gauge voice.e2e_ms.p50, цель p50 <= 1500 ms),
barge-in (interrupt() до синтеза), journal «что услышано/сказал» (redaction). Если intent — не
capability, ответ генерирует локальный LLM (engine.run_task, local-first). agent_engine.py не
меняется: loop ходит в gateway через api.shared.get_engine() (lazy, без cycle на import).
"""
import asyncio
import re
import threading
import time
from collections import deque

from core import obs as _obs
from . import asr as _asr
from . import store as _store
from . import tts as _tts

CAP_RE = re.compile(r'\b([a-z][a-z0-9_]*\.[a-z0-9_.]{2,})\b')


def percentile(values, p):
    return _tts.percentile(values, p)


def parse_intent(text):
    """Детерминированный intent: capability ID вида <namespace>.<name> в тексте -> structured action, иначе — answer (LLM)."""
    m = CAP_RE.search(str(text or ''))
    if m:
        return {'kind': 'capability', 'capability': m.group(1), 'params': {}}
    return {'kind': 'answer', 'prompt': str(text or '')}


def _default_gateway(capability_id, params, confirmation_token=None):
    from api.shared import get_engine
    engine = get_engine()
    if engine is None:
        return {'success': False, 'code': 'engine_unavailable', 'error': 'Engine not loaded'}
    return engine.execute_capability(capability_id, params=params, confirmation_token=confirmation_token)


def _default_llm(prompt):
    from api.shared import get_engine
    engine = get_engine()
    if engine is None:
        return 'Движок не загружен — локальный LLM недоступен.'
    try:
        return asyncio.run(engine.run_task(prompt, mode='fast'))
    except Exception as e:
        return 'Ошибка LLM: %s' % str(e)[:200]


class VoiceLoop:
    """Один voice-turn: run_audio_turn (ASR -> run_turn) или run_turn (текст -> gateway/LLM -> TTS)."""

    def __init__(self, asr=None, tts=None, gateway=None, llm=None, base_dir=None, e2e_window=200):
        self._asr = asr
        self._tts = tts
        self._gateway = gateway or _default_gateway
        self._llm = llm or _default_llm
        self._base_dir = base_dir
        self._e2e = deque(maxlen=int(e2e_window))
        self._barge = threading.Event()
        self._lock = threading.RLock()

    def interrupt(self):
        """Barge-in: прервать текущий turn до TTS-синтеза (playback глушится на клиенте)."""
        self._barge.set()
        _obs.emit('voice.loop', 'barge-in')

    def _asr_transcribe(self, audio_bytes, language):
        if self._asr is not None:
            return self._asr.transcribe(audio_bytes, language=language)
        return _asr.transcribe(audio_bytes, language=language)

    def run_audio_turn(self, audio_bytes, language='ru', confirmation_token=None, synthesize=None):
        asr_res = self._asr_transcribe(audio_bytes, language)
        if not asr_res.get('success'):
            return {'success': False, 'code': asr_res.get('code') or 'asr_failed',
                    'error': asr_res.get('error', ''), 'asr': asr_res}
        turn = self.run_turn(asr_res.get('text') or '', confirmation_token=confirmation_token,
                             synthesize=synthesize, asr_meta=asr_res)
        turn['asr'] = {k: asr_res.get(k) for k in ('tier', 'model', 'backend', 'confidence', 'elapsed_ms')}
        return turn

    def run_turn(self, text, confirmation_token=None, synthesize=None, asr_meta=None):
        t0 = time.perf_counter()
        cid = _obs.new_correlation_id()
        _obs.bind_correlation_id(cid)
        cfg = _store.load_config(self._base_dir)
        loop_cfg = cfg.get('loop') or {}
        text = str(text or '').strip()
        if not text:
            return {'success': False, 'code': 'empty_text', 'error': 'пустой текст'}
        intent = parse_intent(text)
        confirmation_required = False
        action = None
        capability = None
        if intent['kind'] == 'capability':
            capability = intent['capability']
            action = self._gateway(capability, intent.get('params') or {}, confirmation_token)
            if isinstance(action, dict) and action.get('status') == 'confirmation_required':
                confirmation_required = True
                answer = ('Требуется подтверждение действия «%s» (permission: %s). '
                          'Скажите «подтверждаю», чтобы выполнить.' % (capability, action.get('permission')))
            elif isinstance(action, dict) and action.get('success'):
                result = action.get('result')
                snippet = str(result)[:200] if result is not None else ''
                answer = 'Выполнено: %s. %s' % (capability, snippet)
            else:
                answer = 'Не удалось выполнить %s: %s' % (capability, (action or {}).get('error', 'unknown'))
        else:
            raw = self._llm(intent.get('prompt') or text)
            answer = str(raw)[:int(loop_cfg.get('max_answer_chars', 600))]
        audio_b64 = None
        tts_ms = None
        do_synth = loop_cfg.get('synthesize_answers', True) if synthesize is None else bool(synthesize)
        if do_synth and not self._barge.is_set():
            engine = self._tts if self._tts is not None else _tts.get_engine()
            try:
                tr = engine.synthesize(answer)
                if tr.get('success'):
                    audio_b64 = tr.get('audio_b64')
                    tts_ms = tr.get('elapsed_ms')
            except Exception as e:
                _obs.emit('voice.loop', 'tts skipped', level='warning', error=str(e)[:120])
        e2e_ms = round((time.perf_counter() - t0) * 1000, 1)
        with self._lock:
            self._e2e.append(e2e_ms)
            p50 = percentile(list(self._e2e), 50)
            p95 = percentile(list(self._e2e), 95)
        _obs.inc('voice.turns')
        _obs.gauge('voice.e2e_ms.last', e2e_ms)
        if p50 is not None:
            _obs.gauge('voice.e2e_ms.p50', p50)
        if p95 is not None:
            _obs.gauge('voice.e2e_ms.p95', p95)
        _obs.emit('voice.turn', 'voice turn %s' % intent['kind'], correlation_id=cid,
                  intent=intent['kind'], capability=capability,
                  confirmation_required=confirmation_required,
                  e2e_ms=e2e_ms, asr_ms=(asr_meta or {}).get('elapsed_ms'), tts_ms=tts_ms)
        _store.journal_append({
            'kind': 'turn',
            'correlation_id': cid,
            'heard': text,
            'intent': intent['kind'],
            'capability': capability,
            'confirmation_required': confirmation_required,
            'answer': answer,
            'e2e_ms': e2e_ms,
            'asr': {k: (asr_meta or {}).get(k) for k in ('tier', 'backend', 'elapsed_ms')},
        }, base_dir=self._base_dir)
        self._barge.clear()
        return {
            'success': True,
            'correlation_id': cid,
            'transcript': text,
            'intent': intent['kind'],
            'capability': capability,
            'action': action,
            'confirmation_required': confirmation_required,
            'answer': answer,
            'audio_b64': audio_b64,
            'e2e_ms': e2e_ms,
        }


_LOOP = None
_LOOP_LOCK = threading.Lock()


def get_loop():
    global _LOOP
    with _LOOP_LOCK:
        if _LOOP is None:
            _LOOP = VoiceLoop()
        return _LOOP
