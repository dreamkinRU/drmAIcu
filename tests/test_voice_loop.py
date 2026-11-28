# -*- coding: utf-8 -*-
"""Lane3 VOICE (issue #102, R-036): unit-тесты core/voice/loop.py — voice activity loop.

Фейковые gateway (Capability Gateway R-018)/llm/tts/asr — без engine и без моделей:
intent -> structured action через gateway (WRITE -> confirmation_required, явное подтверждение),
иначе локальный LLM; TTS-ответ; метрика voice e2e p50 в OBS; journal; barge-in.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import obs as _obs  # noqa: E402
from core.voice import loop as _loop  # noqa: E402
from core.voice import store as _store  # noqa: E402


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    _obs.reset()
    monkeypatch.setattr(_store, 'VOICE_DIR', str(tmp_path))
    _store.save_config({}, base_dir=str(tmp_path))
    yield tmp_path


class FakeGateway:
    def __init__(self):
        self.calls = []

    def __call__(self, capability_id, params, confirmation_token=None):
        self.calls.append({'capability': capability_id, 'params': params, 'token': confirmation_token})
        if capability_id == 'repos.sync':
            return {'success': True, 'status': 'confirmation_required', 'permission': 'write',
                    'confirmation': {'id': 'tok-1'}}
        return {'success': True, 'status': 'done', 'permission': 'read', 'result': {'ok': True}}


class FakeTTS:
    def __init__(self):
        self.calls = []

    def synthesize(self, text, voice=None, speed=None):
        self.calls.append(text)
        return {'success': True, 'audio_b64': 'UklGRg==', 'format': 'wav', 'elapsed_ms': 7.0}


class FakeLLM:
    def __init__(self):
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return 'ответ локальной модели'


class FakeASR:
    def __init__(self, text='привет, запусти repos.sync'):
        self.text = text

    def transcribe(self, audio_bytes, language='ru'):
        return {'success': True, 'text': self.text, 'tier': 'medium', 'model': 'm',
                'backend': 'local', 'confidence': 0.9, 'elapsed_ms': 11.0, 'retries': 0}


def _make_loop(tmp_path, gateway=None, llm=None, tts=None, asr=None):
    return _loop.VoiceLoop(asr=asr, tts=tts or FakeTTS(), gateway=gateway or FakeGateway(),
                           llm=llm or FakeLLM(), base_dir=str(tmp_path))


def test_parse_intent_capability_vs_answer():
    assert _loop.parse_intent('прочитай agent.context.read пожалуйста') == {
        'kind': 'capability', 'capability': 'agent.context.read', 'params': {}}
    assert _loop.parse_intent('просто вопрос без capability')['kind'] == 'answer'


def test_run_turn_read_capability_auto_executes(tmp_path):
    gw = FakeGateway()
    lp = _make_loop(tmp_path, gateway=gw)
    r = lp.run_turn('выполни agent.context.read')
    assert r['success'] is True and r['intent'] == 'capability'
    assert gw.calls and gw.calls[0]['capability'] == 'agent.context.read'
    assert r['confirmation_required'] is False
    assert 'Выполнено' in r['answer']
    assert r['audio_b64'] == 'UklGRg=='
    gauges = _obs.snapshot_metrics()['gauges']
    assert 'voice.e2e_ms.p50' in gauges and 'voice.e2e_ms.last' in gauges
    assert _obs.snapshot_metrics()['counters'].get('voice.turns') == 1
    rows = [j for j in _store.journal_read(base_dir=str(tmp_path)) if j.get('kind') == 'turn']
    assert rows and rows[0]['heard'] == 'выполни agent.context.read' and 'answer' in rows[0]


def test_run_turn_write_capability_requires_confirmation(tmp_path):
    gw = FakeGateway()
    lp = _make_loop(tmp_path, gateway=gw)
    r = lp.run_turn('сделай repos.sync')
    assert r['success'] is True
    assert r['confirmation_required'] is True
    assert r['action']['status'] == 'confirmation_required'
    assert 'подтверждение' in r['answer'] or 'подтверждаю' in r['answer']
    rows = [j for j in _store.journal_read(base_dir=str(tmp_path)) if j.get('kind') == 'turn']
    assert rows[0]['confirmation_required'] is True


def test_run_turn_answer_intent_uses_llm(tmp_path):
    llm = FakeLLM()
    lp = _make_loop(tmp_path, llm=llm)
    r = lp.run_turn('как дела?')
    assert r['intent'] == 'answer' and llm.prompts == ['как дела?']
    assert r['answer'] == 'ответ локальной модели'


def test_run_turn_empty_text(tmp_path):
    lp = _make_loop(tmp_path)
    r = lp.run_turn('   ')
    assert r['success'] is False and r['code'] == 'empty_text'


def test_run_audio_turn_asr_then_turn(tmp_path):
    lp = _make_loop(tmp_path, asr=FakeASR('привет'))
    r = lp.run_audio_turn(b'RIFF....')
    assert r['success'] is True and r['transcript'] == 'привет'
    assert r['asr']['backend'] == 'local' and r['asr']['tier'] == 'medium'


def test_run_audio_turn_asr_failure_propagates(tmp_path):
    class BadASR:
        def transcribe(self, audio_bytes, language='ru'):
            return {'success': False, 'code': 'cloud_consent_required', 'error': 'нет согласия'}

    lp = _make_loop(tmp_path, asr=BadASR())
    r = lp.run_audio_turn(b'x')
    assert r['success'] is False and r['code'] == 'cloud_consent_required'


def test_barge_in_skips_tts(tmp_path):
    tts = FakeTTS()
    lp = _make_loop(tmp_path, tts=tts)
    lp.interrupt()
    r = lp.run_turn('привет')
    assert r['success'] is True and r['audio_b64'] is None
    assert tts.calls == []


def test_synthesize_disabled(tmp_path):
    tts = FakeTTS()
    lp = _make_loop(tmp_path, tts=tts)
    r = lp.run_turn('привет', synthesize=False)
    assert r['success'] is True and r['audio_b64'] is None and tts.calls == []
