# -*- coding: utf-8 -*-
"""lane44 R-124+R-134 (issue #190): доменный статус voice — core/voice/domain.py + GET /api/voice/domain/status (read-only)."""
import os
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
from core.voice.domain import TARGETS, voice_domain_status  # noqa: E402


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu lane44 e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return TestClient(_LoopbackClient(app))


def test_voice_domain_status_shape():
    st = voice_domain_status()
    assert st['domain'] == 'voice'
    assert set(st['backends']) == {'asr_faster_whisper', 'tts_piper', 'tts_kokoro', 'wakeword_openwakeword'}
    assert all(isinstance(v, bool) for v in st['backends'].values())
    assert 'p50' in st['loop']['e2e_latency_ms'] and 'p95' in st['loop']['e2e_latency_ms']
    assert isinstance(st['channel'], dict) and 'active' in st['channel']
    assert st['targets'] == TARGETS
    assert 'counters' in st['obs'] and 'resources' in st
    assert 'consent' in st and 'config' in st


def test_voice_domain_status_no_audio_leak():
    st = voice_domain_status()
    import json
    blob = json.dumps(st, default=str)
    assert 'audio_b64' not in blob and 'base64' not in blob


def test_api_voice_domain_status_read_only():
    client = build_app()
    r = client.get('/api/voice/domain/status')
    assert r.status_code == 200
    d = r.json()
    assert d['success'] and d['domain'] == 'voice'
    assert 'backends' in d and 'loop' in d and 'channel' in d and 'targets' in d
