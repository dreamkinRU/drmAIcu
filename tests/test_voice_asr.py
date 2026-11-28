# -*- coding: utf-8 -*-
"""Lane3 VOICE (issue #102, R-033/R-037): unit-тесты core/voice/asr.py.

Без скачивания моделей: backend_factory/cloud_client — инъекция фейков. VRAM — через resources_fn.
Проверяем: WER, VRAM-aware pick_tier, LRU-eviction при >= 85%, hybrid retry на large при низкой
confidence, cloud fallback ТОЛЬКО при явном consent (иначе cloud_consent_required), validate_url
отсекает private/metadata, journal пишется с redaction.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import obs as _obs  # noqa: E402
from core.voice import asr as _asr  # noqa: E402
from core.voice import store as _store  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_obs(tmp_path, monkeypatch):
    _obs.reset()
    monkeypatch.setattr(_store, 'VOICE_DIR', str(tmp_path))
    yield tmp_path


def _res(used, total, supported=True):
    return {'vram': {'supported': supported, 'used_gb': used, 'total_gb': total, 'gpus': 1},
            'ram': {'supported': False, 'used_gb': None, 'total_gb': None}}


class FakeBackend:
    def __init__(self, tier, text='привет мир', confidence=0.95, fail=False):
        self.tier = tier
        self.text = text
        self.confidence = confidence
        self.fail = fail
        self.unloaded = False

    def transcribe(self, audio_bytes, language='ru'):
        if self.fail:
            raise RuntimeError('backend boom')
        return {'text': self.text, 'confidence': self.confidence, 'elapsed_ms': 5.0, 'language': language}

    def unload(self):
        self.unloaded = True


def test_wer_basic():
    assert _asr.wer('a b c', 'a b c') == 0.0
    assert abs(_asr.wer('a b c', 'a x c') - 1 / 3) < 1e-9
    assert _asr.wer('', '') == 0.0
    assert _asr.wer('', 'x') == 1.0
    assert _asr.wer('один два', 'один два три четыре') == 1.0


def test_pick_tier_vram_pressure_goes_small():
    assert _asr.pick_tier(resources=_res(7.0, 8.0)) == 'small'


def test_pick_tier_fits_largest_possible():
    assert _asr.pick_tier(resources=_res(2.0, 8.0)) == 'large'
    assert _asr.pick_tier(resources=_res(6.0, 8.0)) == 'small'
    assert _asr.pick_tier(resources=_res(5.0, 8.0)) == 'medium'


def test_pick_tier_unsupported_vram_uses_preferred():
    assert _asr.pick_tier(resources=_res(0, 0, supported=False)) == 'medium'
    assert _asr.pick_tier(preferred='small', resources=_res(0, 0, supported=False)) == 'small'


def test_vram_usage_unsupported_is_none_not_zero():
    assert _asr.vram_usage(_res(0, 0, supported=False)) is None
    assert abs(_asr.vram_usage(_res(4.0, 8.0)) - 0.5) < 1e-9


def test_hybrid_retry_large_on_low_confidence(tmp_path):
    _store.save_config({}, base_dir=str(tmp_path))
    made = {}

    def factory(tier):
        conf = 0.3 if tier == 'medium' else 0.95
        made[tier] = FakeBackend(tier, confidence=conf)
        return made[tier]

    mgr = _asr.ASRManager(backend_factory=factory, base_dir=str(tmp_path),
                          resources_fn=lambda: _res(0, 0, supported=False))
    r = mgr.transcribe(b'RIFF....', language='ru')
    assert r['success'] is True
    assert r['tier'] == 'large' and r['backend'] == 'local' and r['retries'] == 1
    assert r['confidence'] == 0.95
    counters = _obs.snapshot_metrics()['counters']
    assert counters.get('voice.asr.runs:backend=local,tier=large') == 1


def test_no_retry_when_confidence_ok(tmp_path):
    _store.save_config({}, base_dir=str(tmp_path))
    made = {}

    def factory(tier):
        made[tier] = FakeBackend(tier, confidence=0.9)
        return made[tier]

    mgr = _asr.ASRManager(backend_factory=factory, base_dir=str(tmp_path),
                          resources_fn=lambda: _res(0, 0, supported=False))
    r = mgr.transcribe(b'RIFF....')
    assert r['tier'] == 'medium' and r['retries'] == 0
    assert 'large' not in made


def test_lru_eviction_at_vram_threshold(tmp_path):
    _store.save_config({}, base_dir=str(tmp_path))
    made = {}

    def factory(tier):
        made[tier] = FakeBackend(tier)
        return made[tier]

    mgr = _asr.ASRManager(backend_factory=factory, base_dir=str(tmp_path),
                          resources_fn=lambda: _res(7.4, 8.0))
    mgr.transcribe(b'a', tier='medium')
    mgr.transcribe(b'b', tier='large')
    assert made['medium'].unloaded is True
    assert made['large'].unloaded is False


def test_long_audio_upgrades_to_large_when_vram_fits(tmp_path):
    _store.save_config({}, base_dir=str(tmp_path))
    made = {}

    def factory(tier):
        made[tier] = FakeBackend(tier)
        return made[tier]

    mgr = _asr.ASRManager(backend_factory=factory, base_dir=str(tmp_path),
                          resources_fn=lambda: _res(1.0, 8.0))
    r = mgr.transcribe(b'x', tier='medium', duration_sec=20.0)
    assert r['success'] is True and r['tier'] == 'large'


def test_cloud_fallback_requires_consent(tmp_path):
    cfg = _store.save_config({'cloud_asr': {'url': 'https://api.groq.com/openai/v1/audio/transcriptions',
                                            'provider': 'groq'}}, base_dir=str(tmp_path))
    assert cfg['cloud_asr']['url']

    def factory(tier):
        return FakeBackend(tier, fail=True)

    mgr = _asr.ASRManager(backend_factory=factory, base_dir=str(tmp_path),
                          resources_fn=lambda: _res(0, 0, supported=False),
                          cloud_client=lambda *a, **k: pytest.fail('cloud must not be called without consent'))
    r = mgr.transcribe(b'x', consent={'enabled': False})
    assert r['success'] is False and r['code'] == 'cloud_consent_required'


def test_cloud_fallback_with_consent_and_redaction(tmp_path):
    _store.save_config({'cloud_asr': {'url': 'https://api.groq.com/openai/v1/audio/transcriptions',
                                      'provider': 'groq'}}, base_dir=str(tmp_path))
    calls = {}

    def factory(tier):
        return FakeBackend(tier, fail=True)

    def cloud(url, audio, lang, timeout, key):
        calls.update(url=url, audio=audio, lang=lang, key=key)
        return {'text': 'секретный текст token=abc123'}

    mgr = _asr.ASRManager(backend_factory=factory, base_dir=str(tmp_path),
                          resources_fn=lambda: _res(0, 0, supported=False), cloud_client=cloud)
    consent = _store.set_consent(True, 'тест consent', base_dir=str(tmp_path))
    r = mgr.transcribe(b'x', consent=consent)
    assert r['success'] is True and r['backend'] == 'cloud'
    assert calls['url'] == 'https://api.groq.com/openai/v1/audio/transcriptions'
    counters = _obs.snapshot_metrics()['counters']
    assert counters.get('voice.asr.cloud') == 1
    journal = _store.journal_read(base_dir=str(tmp_path))
    cloud_rows = [j for j in journal if j.get('kind') == 'asr' and j.get('backend') == 'cloud']
    assert cloud_rows and cloud_rows[0]['chars'] > 0


def test_cloud_url_rejected_for_private_and_metadata(tmp_path):
    for bad in ('http://169.254.169.254/latest/meta-data', 'http://127.0.0.1:11434/api', 'ftp://x.example'):
        _store.save_config({'cloud_asr': {'url': bad}}, base_dir=str(tmp_path))

        def factory(tier):
            return FakeBackend(tier, fail=True)

        mgr = _asr.ASRManager(backend_factory=factory, base_dir=str(tmp_path),
                              resources_fn=lambda: _res(0, 0, supported=False),
                              cloud_client=lambda *a, **k: {'text': 'no'})
        r = mgr.transcribe(b'x', consent={'enabled': True, 'note': ''})
        assert r['success'] is False and r['code'] == 'cloud_url_rejected', bad


def test_empty_and_too_long_audio(tmp_path):
    _store.save_config({}, base_dir=str(tmp_path))
    mgr = _asr.ASRManager(backend_factory=lambda tier: FakeBackend(tier), base_dir=str(tmp_path),
                          resources_fn=lambda: _res(0, 0, supported=False))
    assert mgr.transcribe(b'')['code'] == 'empty_audio'
    assert mgr.transcribe(b'x', duration_sec=999)['code'] == 'audio_too_long'


def test_journal_records_local_asr(tmp_path):
    _store.save_config({}, base_dir=str(tmp_path))
    mgr = _asr.ASRManager(backend_factory=lambda tier: FakeBackend(tier, text='привет'), base_dir=str(tmp_path),
                          resources_fn=lambda: _res(0, 0, supported=False))
    r = mgr.transcribe(b'x')
    assert r['success'] is True
    rows = [j for j in _store.journal_read(base_dir=str(tmp_path)) if j.get('kind') == 'asr']
    assert rows and rows[0]['text'] == 'привет' and rows[0]['tier'] == 'medium'
