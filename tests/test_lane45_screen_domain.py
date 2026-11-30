# -*- coding: utf-8 -*-
"""lane45 R-125+R-135 (issue #192): доменный статус computer-use — core/screen/domain.py + GET /api/screen/domain/status (read-only)."""
import os
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
from core.screen.domain import TARGETS, screen_domain_status  # noqa: E402


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu lane45 e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return TestClient(_LoopbackClient(app))


def test_screen_domain_status_shape():
    st = screen_domain_status()
    assert st['domain'] == 'screen'
    assert 'tesseract' in st['backends'] and 'paddleocr' in st['backends']
    assert st['active_vision_tier'] in ('small', 'large', None) or isinstance(st['active_vision_tier'], str)
    assert st['targets'] == TARGETS
    assert 'counters' in st['obs'] and 'resources' in st
    assert 'computer_use_success_rate' in st
    assert 'config' in st


def test_screen_domain_status_no_pixels():
    st = screen_domain_status()
    import json
    blob = json.dumps(st, default=str)
    assert 'png_b64' not in blob and 'image/png' not in blob


def test_api_screen_domain_status_read_only():
    client = build_app()
    r = client.get('/api/screen/domain/status')
    assert r.status_code == 200
    d = r.json()
    assert d['success'] and d['domain'] == 'screen'
    assert 'backends' in d and 'active_vision_tier' in d and 'targets' in d
