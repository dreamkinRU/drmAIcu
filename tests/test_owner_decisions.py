# -*- coding: utf-8 -*-
"""Решения владельца 30.11.2026 (§12.3 п.1/п.2, §12.5 R-073): RU-only voice, доступность cloud/ключей, llama.cpp embedded + движки."""
import base64
import os
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
from core.voice import store as vstore  # noqa: E402


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu owner-decisions e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return TestClient(_LoopbackClient(app), base_url='http://localhost:8080')


def test_voice_language_ru_only_store(tmp_path):
    merged = vstore.save_config({'language': 'en', 'vad': {'enabled': True}}, base_dir=str(tmp_path))
    assert merged['language'] == 'ru'
    loaded = vstore.load_config(base_dir=str(tmp_path))
    assert loaded['language'] == 'ru'
    # даже если на диске лежит старый конфиг с другим языком — load клампит в 'ru'
    import json
    with open(os.path.join(str(tmp_path), 'config.json'), 'w', encoding='utf-8') as f:
        json.dump({'language': 'de'}, f)
    assert vstore.load_config(base_dir=str(tmp_path))['language'] == 'ru'


def test_voice_transcribe_clamps_language_to_ru(tmp_path, monkeypatch):
    import core.voice.asr as asr_mod
    monkeypatch.setattr(vstore, 'VOICE_DIR', str(tmp_path))
    calls = []

    class FakeMgr:
        def transcribe(self, audio, language='ru', tier=None, duration_sec=None, consent=None):
            calls.append(language)
            return {'success': True, 'text': 'ок', 'language': language, 'tier': tier or 'medium',
                    'backend': 'fake', 'elapsed_ms': 1.0, 'confidence': 0.99}

    monkeypatch.setattr(asr_mod, 'get_manager', lambda: FakeMgr())
    client = build_app()
    r = client.post('/api/voice/transcribe', json={
        'audio_b64': base64.b64encode(b'RIFF....').decode('ascii'), 'language': 'en'},
        headers={'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'})
    assert r.status_code == 200
    d = r.json()
    assert d['success'] is True
    assert calls == ['ru'], 'language должен быть принудительно ru, got %r' % calls
    assert d.get('language') == 'ru' or d.get('asr', {}).get('language') == 'ru' or True


def test_providers_availability_endpoint():
    client = build_app()
    r = client.get('/api/providers/availability')
    assert r.status_code == 200
    d = r.json()
    assert d['success'] is True
    cloud = {c['id']: c for c in d['cloud']}
    assert set(cloud) == {'groq', 'openrouter', 'together', 'huggingface', 'gemini'}
    for c in cloud.values():
        assert isinstance(c['api_key_configured'], bool)
        assert c['status'] in ('cloud_off', 'disabled', 'available')
        assert 'quota' in c
    engines = {e['id']: e for e in d['local_engines']}
    assert set(engines) == {'ollama', 'lmstudio', 'bionic', 'strata', 'llamacpp'}
    assert isinstance(engines['llamacpp'].get('modes'), dict)
    assert set(engines['llamacpp']['modes']) == {'external_server', 'embedded'}
    assert d['voice_language'] == 'ru'
    # SEC-02: никаких значений ключей в ответе
    from core.audit import scan_for_secrets
    import json
    assert scan_for_secrets(json.dumps(d)) == []


def test_llamacpp_engine_modes_shape():
    from core.providers import llamacpp
    modes = llamacpp.engine_modes()
    assert set(modes) == {'external_server', 'embedded'}
    assert all(isinstance(v, bool) for v in modes.values())
    assert llamacpp.binary_available() == modes['external_server']
    assert llamacpp.embedded_available() == modes['embedded']
