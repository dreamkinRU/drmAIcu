# -*- coding: utf-8 -*-
"""Lane27 OFFLINE-VOICE (issue #157, §9.1 волна 5): R-107 локальный ASR + R-108 локальный TTS — unit/e2e.

core/voice/local_models.py (каталог/кэш data/voice/models/, download с инъекцией hf_snapshot/http_get,
SSRF-gate, прогресс), core/voice/asr_local.py (провайдер local:<tier>, VRAM-aware pick, LRU-eviction,
local_model_missing), core/voice/tts_local.py (local:piper, voice/speed, VRAM/CPU, cloud — только opt-in ADR-09),
интеграция провайдера local: в канал core/voice/asr.py + tts.py (fallback на текущий провайдер),
REST api/routes_voice_local.py (slim-окружение, как tests/test_voice_api.py: FastAPI + local_origin_guard +
plugin_router + ALL_ROUTERS; loopback-shim клиент). Без скачивания реальных моделей — моки/fixtures.
"""
import base64
import io
import json
import os
import sys
import types
import wave

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core import obs as _obs  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
from core.voice import asr as _asr  # noqa: E402
from core.voice import asr_local as _asr_local  # noqa: E402
from core.voice import local_models as _lm  # noqa: E402
from core.voice import store as _store  # noqa: E402
from core.voice import tts as _tts  # noqa: E402
from core.voice import tts_local as _tts_local  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    _obs.reset()
    monkeypatch.setattr(_store, 'VOICE_DIR', str(tmp_path))
    _asr_local.reset_managers()
    _tts_local.reset_managers()
    yield tmp_path


def _res(used, total, supported=True):
    return {'vram': {'supported': supported, 'used_gb': used, 'total_gb': total, 'gpus': 1},
            'ram': {'supported': False, 'used_gb': None, 'total_gb': None}}


def _install_asr(tmp_path, tier):
    info = next(e for e in _lm.catalog_entries('asr', str(tmp_path)) if e['id'] == tier)
    d = os.path.join(str(tmp_path), 'models', 'asr', info['file'])
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, 'model.bin'), 'wb') as f:
        f.write(b'\x00' * 16)
    return d


def _install_tts(tmp_path, voice_id):
    info = next(e for e in _lm.catalog_entries('tts', str(tmp_path)) if e['id'] == voice_id)
    p = os.path.join(str(tmp_path), 'models', 'tts', info['file'])
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'wb') as f:
        f.write(b'ONNX')
    with open(p + '.json', 'wb') as f:
        f.write(b'{}')
    return p


def _wav_bytes(seconds=0.05, sample_rate=22050):
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(b'\x00\x00' * int(seconds * sample_rate))
    return buf.getvalue()


class FakeLocalASRBackend:
    def __init__(self, tier, text='локальный текст', confidence=0.93, fail=False):
        self.tier = tier
        self.text = text
        self.confidence = confidence
        self.fail = fail
        self.use_cuda = False
        self.unloaded = False

    def transcribe(self, audio_bytes, language='ru'):
        if self.fail:
            raise RuntimeError('local boom')
        return {'text': self.text, 'confidence': self.confidence, 'elapsed_ms': 7.0, 'language': language}

    def unload(self):
        self.unloaded = True


class FakeLocalPiperBackend:
    def __init__(self, voice_id, use_cuda=False):
        self.voice_id = voice_id
        self.use_cuda = use_cuda
        self.sample_rate = 22050
        self.calls = []

    def synthesize(self, text, speed=1.0):
        self.calls.append((text, speed))
        return _wav_bytes()

    def unload(self):
        pass


# ---------------------------------------------------------------- local_models


def test_catalog_entries_and_find():
    asr_ids = [e['id'] for e in _lm.catalog_entries('asr')]
    assert asr_ids == ['small', 'medium', 'large']
    tts_ids = [e['id'] for e in _lm.catalog_entries('tts')]
    assert 'ru-RU-dmitri-medium' in tts_ids
    assert [e['id'] for e in _lm.catalog_entries('wakeword')] == ['hey_jarvis']
    assert _lm.find_entry('asr', 'medium')['model'] == 'Systran/faster-whisper-medium'
    assert _lm.find_entry('asr', 'nope') is None
    with pytest.raises(_lm.LocalModelError):
        _lm.catalog_entries('nope')


def test_local_path_rejects_traversal(tmp_path):
    with open(os.path.join(str(tmp_path), 'models.json'), 'w', encoding='utf-8') as f:
        json.dump({'asr': {'tiers': {'evil': {'model': 'x/y', 'file': '../evil'}}}}, f)
    with pytest.raises(_lm.LocalModelError) as ei:
        _lm.local_path('asr', 'evil', str(tmp_path))
    assert ei.value.code == 'bad_name'
    with pytest.raises(_lm.LocalModelError) as ei2:
        _lm.local_path('asr', 'unknown', str(tmp_path))
    assert ei2.value.code == 'unknown_model'


def test_is_installed_asr_needs_model_bin_and_tts_file(tmp_path):
    assert _lm.is_installed('asr', 'medium', str(tmp_path)) is False
    d = os.path.join(str(tmp_path), 'models', 'asr', 'faster-whisper-medium')
    os.makedirs(d)
    assert _lm.is_installed('asr', 'medium', str(tmp_path)) is False
    with open(os.path.join(d, 'model.bin'), 'wb') as f:
        f.write(b'x')
    assert _lm.is_installed('asr', 'medium', str(tmp_path)) is True
    assert _lm.is_installed('tts', 'ru-RU-dmitri-medium', str(tmp_path)) is False
    _install_tts(tmp_path, 'ru-RU-dmitri-medium')
    assert _lm.is_installed('tts', 'ru-RU-dmitri-medium', str(tmp_path)) is True


def test_list_models_reports_installed_and_bytes(tmp_path):
    _install_asr(tmp_path, 'small')
    rows = _lm.list_models(str(tmp_path))
    by = {(r['kind'], r['id']): r for r in rows}
    assert by[('asr', 'small')]['installed'] is True and by[('asr', 'small')]['bytes'] == 16
    assert by[('asr', 'large')]['installed'] is False and by[('asr', 'large')]['bytes'] == 0
    assert by[('tts', 'ru-RU-dmitri-medium')]['kind'] == 'tts'
    assert all(r['path'].startswith('models/') for r in rows)


def test_download_asr_via_fake_hf_snapshot(tmp_path):
    calls = {}

    def fake_snapshot(repo_id=None, local_dir=None, **kw):
        calls['repo_id'] = repo_id
        os.makedirs(local_dir, exist_ok=True)
        with open(os.path.join(local_dir, 'model.bin'), 'wb') as f:
            f.write(b'\x01' * 32)
        return local_dir

    r = _lm.download('asr', 'medium', base_dir=str(tmp_path), hf_snapshot=fake_snapshot)
    assert r['success'] is True and r['downloaded'] is True and r['backend'] == 'huggingface_hub'
    assert calls['repo_id'] == 'Systran/faster-whisper-medium'
    assert r['installed'] is True and r['bytes'] == 32
    assert _lm.is_installed('asr', 'medium', str(tmp_path)) is True
    prog = _lm.progress_snapshot()
    assert prog['asr:medium']['state'] == 'done' and prog['asr:medium']['bytes'] == 32
    r2 = _lm.download('asr', 'medium', base_dir=str(tmp_path), hf_snapshot=fake_snapshot)
    assert r2['success'] is True and r2['already_installed'] is True and r2['downloaded'] is False


def test_download_tts_via_fake_http_get(tmp_path):
    seen = []

    def fake_get(url, dest, timeout=120.0, progress=None):
        seen.append(url)
        with open(dest, 'wb') as f:
            f.write(b'DATA-' + os.path.basename(dest).encode())
        if progress is not None:
            progress(10, 10)
        return 10

    r = _lm.download('tts', 'ru-RU-dmitri-medium', base_dir=str(tmp_path), http_get=fake_get)
    assert r['success'] is True and r['backend'] == 'https' and r['installed'] is True
    assert len(seen) == 2 and seen[0].endswith('.onnx') and seen[1].endswith('.onnx.json')
    assert _lm.is_installed('tts', 'ru-RU-dmitri-medium', str(tmp_path)) is True
    assert _lm.progress_snapshot()['tts:ru-RU-dmitri-medium']['state'] == 'done'


def test_download_rejects_ssrf_urls(tmp_path):
    with open(os.path.join(str(tmp_path), 'models.json'), 'w', encoding='utf-8') as f:
        json.dump({'tts': {'voices': [{'id': 'evil', 'file': 'evil.onnx', 'url': 'http://127.0.0.1:9/x.onnx',
                                       'config_url': 'http://169.254.169.254/latest'}]}}, f)
    r = _lm.download('tts', 'evil', base_dir=str(tmp_path), http_get=lambda *a, **k: 0)
    assert r['success'] is False and r['code'] == 'url_rejected'
    assert _lm.progress_snapshot()['tts:evil']['state'] == 'error'


def test_download_validation_errors(tmp_path):
    assert _lm.download('nope', 'x', base_dir=str(tmp_path))['code'] == 'bad_kind'
    assert _lm.download('asr', 'nope', base_dir=str(tmp_path))['code'] == 'unknown_model'


def test_download_asr_without_hub_reports_missing(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, 'huggingface_hub', None)
    r = _lm.download('asr', 'small', base_dir=str(tmp_path))
    assert r['success'] is False and r['code'] == 'huggingface_hub_missing'


def test_remove_model(tmp_path):
    _install_asr(tmp_path, 'small')
    r = _lm.remove('asr', 'small', str(tmp_path))
    assert r['success'] is True and _lm.is_installed('asr', 'small', str(tmp_path)) is False


# ---------------------------------------------------------------- asr_local (R-107)


def test_parse_provider_asr():
    assert _asr_local.parse_provider('local:medium') == 'medium'
    assert _asr_local.parse_provider('local:') == ''
    assert _asr_local.parse_provider('cloud') is None
    assert _asr_local.parse_provider(None) is None


def test_pick_local_tier_only_installed_and_vram(tmp_path):
    assert _asr_local.pick_local_tier(base_dir=str(tmp_path)) is None
    _install_asr(tmp_path, 'medium')
    _install_asr(tmp_path, 'large')
    assert _asr_local.installed_tiers(str(tmp_path)) == ['medium', 'large']
    assert _asr_local.pick_local_tier(base_dir=str(tmp_path), resources=_res(0, 0, supported=False)) == 'medium'
    assert _asr_local.pick_local_tier(preferred='large', base_dir=str(tmp_path), resources=_res(1.0, 8.0)) == 'large'
    assert _asr_local.pick_local_tier(base_dir=str(tmp_path), resources=_res(1.0, 8.0), duration_sec=20.0) == 'large'
    assert _asr_local.pick_local_tier(base_dir=str(tmp_path), resources=_res(7.4, 8.0)) == 'medium'
    _install_asr(tmp_path, 'small')
    assert _asr_local.pick_local_tier(base_dir=str(tmp_path), resources=_res(7.4, 8.0)) == 'small'


def test_local_asr_manager_ok(tmp_path):
    _install_asr(tmp_path, 'medium')
    made = {}

    def factory(tier):
        made[tier] = FakeLocalASRBackend(tier)
        return made[tier]

    mgr = _asr_local.LocalASRManager(backend_factory=factory, base_dir=str(tmp_path),
                                     resources_fn=lambda: _res(0, 0, supported=False))
    r = mgr.transcribe(b'RIFF....', language='ru', provider='local:medium')
    assert r['success'] is True and r['backend'] == 'local' and r['provider'] == 'local:medium'
    assert r['tier'] == 'medium' and r['text'] == 'локальный текст' and r['model'].endswith('faster-whisper-medium')
    counters = _obs.snapshot_metrics()['counters']
    assert counters.get('voice.asr.local.runs:tier=medium') == 1
    assert counters.get('voice.asr.runs:backend=local,tier=medium') == 1
    rows = [j for j in _store.journal_read(base_dir=str(tmp_path)) if j.get('kind') == 'asr']
    assert rows and rows[0]['backend'] == 'local:medium'


def test_local_asr_manager_missing_model_falls_back_signal(tmp_path):
    mgr = _asr_local.LocalASRManager(backend_factory=lambda tier: FakeLocalASRBackend(tier),
                                     base_dir=str(tmp_path),
                                     resources_fn=lambda: _res(0, 0, supported=False))
    r = mgr.transcribe(b'x', provider='local:medium')
    assert r['success'] is False and r['code'] == 'local_model_missing'
    assert r['installed'] == [] and 'asr.py' in r['fallback']


def test_local_asr_manager_validation(tmp_path):
    mgr = _asr_local.LocalASRManager(backend_factory=lambda tier: FakeLocalASRBackend(tier),
                                     base_dir=str(tmp_path),
                                     resources_fn=lambda: _res(0, 0, supported=False))
    assert mgr.transcribe(b'x', provider='cloud:x')['code'] == 'unknown_provider'
    assert mgr.transcribe(b'x', provider='local:huge')['code'] == 'unknown_tier'
    assert mgr.transcribe(b'', provider='local:medium')['code'] == 'empty_audio'
    assert mgr.transcribe(b'x', provider='local:medium', duration_sec=999)['code'] == 'audio_too_long'


def test_local_asr_eviction_at_vram_threshold(tmp_path):
    _install_asr(tmp_path, 'small')
    _install_asr(tmp_path, 'medium')
    made = {}

    def factory(tier):
        made[tier] = FakeLocalASRBackend(tier)
        return made[tier]

    mgr = _asr_local.LocalASRManager(backend_factory=factory, base_dir=str(tmp_path),
                                     resources_fn=lambda: _res(7.4, 8.0))
    assert mgr.transcribe(b'a', provider='local:medium')['success'] is True
    assert mgr.transcribe(b'b', provider='local:small')['success'] is True
    assert made['medium'].unloaded is True
    assert made['small'].unloaded is False


def test_asr_channel_local_provider_and_fallback(tmp_path, monkeypatch):
    _store.save_config({}, base_dir=str(tmp_path))
    local_made = {}

    def local_factory(tier):
        local_made[tier] = FakeLocalASRBackend(tier)
        return local_made[tier]

    monkeypatch.setattr(_asr_local, 'get_manager',
                        lambda base_dir=None, resources_fn=None: _asr_local.LocalASRManager(
                            backend_factory=local_factory, base_dir=base_dir, resources_fn=resources_fn))
    fallback_made = {}

    def fallback_factory(tier):
        fallback_made[tier] = FakeLocalASRBackend(tier, text='фолбэк')
        return fallback_made[tier]

    mgr = _asr.ASRManager(backend_factory=fallback_factory, base_dir=str(tmp_path),
                          resources_fn=lambda: _res(0, 0, supported=False))
    _install_asr(tmp_path, 'medium')
    r = mgr.transcribe(b'x', provider='local:medium')
    assert r['success'] is True and r['provider'] == 'local:medium' and r['text'] == 'локальный текст'
    assert 'medium' in local_made and 'medium' not in fallback_made
    _lm.remove('asr', 'medium', str(tmp_path))
    r2 = mgr.transcribe(b'x', provider='local:medium')
    assert r2['success'] is True and r2.get('provider_fallback') == 'local_model_missing'
    assert r2['text'] == 'фолбэк' and r2['backend'] == 'local'
    assert 'medium' in fallback_made
    assert mgr.transcribe(b'x', provider='bogus')['code'] == 'unknown_provider'


# ---------------------------------------------------------------- tts_local (R-108)


def test_parse_provider_tts():
    assert _tts_local.parse_provider('local:piper') == 'piper'
    assert _tts_local.parse_provider('local:ru-RU-irina-medium') == 'ru-RU-irina-medium'
    assert _tts_local.parse_provider('kokoro') is None


def test_cuda_available_unsupported_is_false():
    assert _tts_local.cuda_available(_res(0, 0, supported=False)) is False
    assert _tts_local.cuda_available(_res(1.0, 8.0)) is True


def test_local_tts_manager_ok_speed_clamp_and_metrics(tmp_path):
    _install_tts(tmp_path, 'ru-RU-dmitri-medium')
    made = {}

    def factory(voice_id):
        made[voice_id] = FakeLocalPiperBackend(voice_id, use_cuda=False)
        return made[voice_id]

    mgr = _tts_local.LocalTTSManager(backend_factory=factory, base_dir=str(tmp_path),
                                     resources_fn=lambda: _res(0, 0, supported=False))
    r = mgr.synthesize('Привет, это локальный TTS.', provider='local:piper', speed=10.0)
    assert r['success'] is True and r['backend'] == 'local:piper' and r['provider'] == 'local:piper'
    assert r['voice'] == 'ru-RU-dmitri-medium' and r['speed'] == 2.0 and r['use_cuda'] is False
    wav = base64.b64decode(r['audio_b64'])
    assert wav[:4] == b'RIFF'
    assert made['ru-RU-dmitri-medium'].calls[-1][1] == 2.0
    counters = _obs.snapshot_metrics()['counters']
    assert counters.get('voice.tts.local.runs:voice=ru-RU-dmitri-medium') == 1
    assert 'voice.tts.local.p95_ms' in _obs.snapshot_metrics()['gauges']
    rows = [j for j in _store.journal_read(base_dir=str(tmp_path)) if j.get('kind') == 'tts']
    assert rows and rows[0]['backend'] == 'local:piper'


def test_local_tts_voice_prefixed_and_unknown(tmp_path):
    _install_tts(tmp_path, 'ru-RU-irina-medium')
    mgr = _tts_local.LocalTTSManager(backend_factory=lambda v: FakeLocalPiperBackend(v), base_dir=str(tmp_path),
                                     resources_fn=lambda: _res(0, 0, supported=False))
    r = mgr.synthesize('текст', voice='local:ru-RU-irina-medium')
    assert r['success'] is True and r['voice'] == 'ru-RU-irina-medium'
    assert mgr.synthesize('текст', voice='no-such')['code'] == 'unknown_voice'
    assert mgr.synthesize('', provider='local:piper')['code'] == 'empty_text'
    assert mgr.synthesize('x' * 2001)['code'] == 'text_too_long'
    assert mgr.synthesize('текст', provider='edge-tts')['code'] == 'unknown_provider'


def test_local_tts_missing_model_cloud_optin_only(tmp_path):
    mgr = _tts_local.LocalTTSManager(backend_factory=lambda v: FakeLocalPiperBackend(v), base_dir=str(tmp_path),
                                     resources_fn=lambda: _res(0, 0, supported=False))
    r = mgr.synthesize('текст', provider='local:piper')
    assert r['success'] is False and r['code'] == 'local_model_missing'
    assert r['installed'] == [] and 'ADR-09' in r['cloud_fallback']


def test_tts_channel_local_provider_and_fallback(tmp_path, monkeypatch):
    _store.save_config({}, base_dir=str(tmp_path))
    _install_tts(tmp_path, 'ru-RU-dmitri-medium')
    local_made = {}

    def local_factory(vid):
        local_made[vid] = FakeLocalPiperBackend(vid)
        return local_made[vid]

    monkeypatch.setattr(_tts_local, 'get_manager',
                        lambda base_dir=None, resources_fn=None: _tts_local.LocalTTSManager(
                            backend_factory=local_factory, base_dir=base_dir, resources_fn=resources_fn))
    default_made = {}

    def default_factory(voice_id, info):
        default_made[voice_id] = FakeLocalPiperBackend(voice_id)
        return default_made[voice_id]

    engine = _tts.TTSEngine(backend_factory=default_factory, base_dir=str(tmp_path))
    r = engine.synthesize('привет', provider='local:piper')
    assert r['success'] is True and r['backend'] == 'local:piper'
    assert 'ru-RU-dmitri-medium' in local_made and not default_made
    _lm.remove('tts', 'ru-RU-dmitri-medium', str(tmp_path))
    r2 = engine.synthesize('привет', provider='local:piper')
    assert r2['success'] is True and r2.get('provider_fallback') == 'local_model_missing'
    assert 'ru-RU-dmitri-medium' in default_made


# ---------------------------------------------------------------- REST api/routes_voice_local.py


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu voice-local e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


def test_voice_local_router_registered():
    from api.routes_voice_local import router
    paths = {r.path for r in router.routes}
    assert '/api/voice/local/status' in paths
    assert '/api/voice/local/models' in paths
    assert '/api/voice/local/download' in paths
    assert any('voice_local_router' in line for line in open(os.path.join(BASE, 'api', '__init__.py'), encoding='utf-8'))


def test_local_status_read_only(client):
    r = client.get('/api/voice/local/status')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert set(data['backends']) == {'asr_faster_whisper', 'tts_piper', 'huggingface_hub'}
    assert isinstance(data['providers']['asr'], list) and isinstance(data['models'], list)
    assert any(m['kind'] == 'asr' and m['id'] == 'medium' for m in data['models'])
    assert isinstance(data['progress'], dict)
    assert 'vram' in data['resources']


def test_local_models_read_only(client):
    r = client.get('/api/voice/local/models')
    assert r.status_code == 200
    data = r.json()
    assert data['catalog'].get('asr', {}).get('tiers')
    assert all('installed' in m and 'bytes' in m for m in data['models'])


def test_local_download_requires_origin(client):
    r = client.post('/api/voice/local/download', json={'kind': 'asr', 'id': 'small'})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'


def test_local_download_validation(client):
    r = client.post('/api/voice/local/download', json={'kind': 'nope', 'id': 'x'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'bad_kind'
    r = client.post('/api/voice/local/download', json={'kind': 'asr'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'empty_id'
    r = client.post('/api/voice/local/download', json={'kind': 'asr', 'id': 'nope'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'unknown_model'


def test_local_download_tts_via_fake_http(client, tmp_path, monkeypatch):
    def fake_get(url, dest, timeout=120.0, progress=None):
        with open(dest, 'wb') as f:
            f.write(b'ONNXDATA')
        return 8

    monkeypatch.setattr(_lm, '_default_http_get', fake_get)
    r = client.post('/api/voice/local/download', json={'kind': 'tts', 'id': 'ru-RU-dmitri-medium'},
                    headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['downloaded'] is True and data['backend'] == 'https'
    assert data['installed'] is True and data['bytes'] > 0 and data['correlation_id']
    assert _lm.is_installed('tts', 'ru-RU-dmitri-medium', str(tmp_path)) is True
    counters = _obs.snapshot_metrics()['counters']
    assert counters.get('voice.local.download:kind=tts,result=ok') == 1
    journal = _store.journal_read(base_dir=str(tmp_path))
    assert any(j.get('kind') == 'local_model' and j.get('model_id') == 'ru-RU-dmitri-medium' for j in journal)
    status = client.get('/api/voice/local/status').json()
    assert status['progress']['tts:ru-RU-dmitri-medium']['state'] == 'done'
    assert {'id': 'ru-RU-dmitri-medium', 'installed': True} in status['providers']['tts_voices']


def test_local_download_asr_via_fake_hub(client, tmp_path, monkeypatch):
    fake_hub = types.ModuleType('huggingface_hub')
    fake_hub.__version__ = '0.0-fake'

    def snapshot_download(repo_id=None, local_dir=None, **kw):
        os.makedirs(local_dir, exist_ok=True)
        with open(os.path.join(local_dir, 'model.bin'), 'wb') as f:
            f.write(b'\x02' * 24)
        return local_dir

    fake_hub.snapshot_download = snapshot_download
    monkeypatch.setitem(sys.modules, 'huggingface_hub', fake_hub)
    r = client.post('/api/voice/local/download', json={'kind': 'asr', 'id': 'small'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True and r.json()['backend'] == 'huggingface_hub'
    assert _lm.is_installed('asr', 'small', str(tmp_path)) is True
    status = client.get('/api/voice/local/status').json()
    assert 'local:small' in status['providers']['asr']


def test_security_audit_lists_local_download(client):
    r = client.get('/api/security/audit')
    assert r.status_code == 200
    paths = {e['path'] for e in r.json()['mutating_api']}
    assert '/api/voice/local/download' in paths
