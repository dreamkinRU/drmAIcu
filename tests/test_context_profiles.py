# -*- coding: utf-8 -*-
"""Lane30 CONTEXT (issue #160, R-113 · CTX-01, волна 6): тесты core/context.py + api/routes_context.py.

Unit: профили (minimal/roadmap-work/debug/voice), сессия set/get/reset, read-only preview
(список файлов + оценка токенов, сессию не меняет), лимит max_tokens + усечение по приоритету
docs → code → rest, скоринг по query, RAG-hook set_ranker (только подбор файлов),
allowlist безопасности (data/secrets/критичные конфиги/symlink/traversal не попадают).
E2E REST: тот же wiring, что в main.py (FastAPI + local_origin_guard + ALL_ROUTERS), TestClient
+ loopback-shim. Read-only GET без Origin → 200; POST /api/context/profile без Origin → 403
origin_required, с чужим Origin → 403, с валидным loopback-Origin + неизвестный профиль → 400,
с валидным профилем → 200 и current меняется.

Запуск: python -m pytest tests/test_context_profiles.py -q
"""
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import patch_engine  # noqa: E402
from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard, audit_mutating_routes  # noqa: E402
from core import context as _ctx  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu context e2e')
    app.middleware('http')(local_origin_guard)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return app


@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    _ctx.reset_session()
    _ctx.set_ranker(None)
    monkeypatch.setattr(patch_engine, 'BASE', str(tmp_path))
    (tmp_path / 'docs').mkdir()
    (tmp_path / 'core' / 'voice').mkdir(parents=True)
    (tmp_path / 'api').mkdir()
    (tmp_path / 'data' / 'plugins' / 'secrets').mkdir(parents=True)
    (tmp_path / 'README.md').write_text('# drmAIcu\n\nLocal-first AI assistant.\n', encoding='utf-8')
    (tmp_path / 'docs' / 'ROADMAP_CONSOLIDATED.md').write_text('# ROADMAP\n\nПлан R-113 context.\n', encoding='utf-8')
    (tmp_path / 'docs' / 'HANDOFF.md').write_text('# HANDOFF\n\nПередача.\n', encoding='utf-8')
    (tmp_path / 'docs' / 'ARCHITECTURE.md').write_text('# ARCH\n\nАрхитектура.\n', encoding='utf-8')
    (tmp_path / 'docs' / 'VOICE.md').write_text('# VOICE\n\nГолос.\n', encoding='utf-8')
    (tmp_path / 'docs' / 'BIG.md').write_text('# BIG\n\n' + ('x' * 10000) + '\n', encoding='utf-8')
    (tmp_path / 'core' / 'voice' / 'loop.py').write_text('def loop():\n    return "voice"\n', encoding='utf-8')
    (tmp_path / 'api' / 'routes_voice.py').write_text('router = None\n', encoding='utf-8')
    (tmp_path / 'settings.json').write_text('{"secret": "x"}', encoding='utf-8')
    (tmp_path / 'data' / 'plugins' / 'secrets' / 'key.md').write_text('# secret\n', encoding='utf-8')
    yield tmp_path
    _ctx.reset_session()
    _ctx.set_ranker(None)


# --- unit: профили и сессия ---

def test_profiles_allowlist_and_default():
    names = {p['name'] for p in _ctx.list_profiles()}
    assert {'minimal', 'roadmap-work', 'debug', 'voice'} <= names
    assert _ctx.DEFAULT_PROFILE == 'roadmap-work'
    assert _ctx.get_profile() == 'roadmap-work'
    cur = [p for p in _ctx.list_profiles() if p['is_current']]
    assert len(cur) == 1 and cur[0]['name'] == 'roadmap-work'


def test_set_profile_validates_and_session():
    assert _ctx.set_profile('DEBUG') == 'debug'
    assert _ctx.get_profile() == 'debug'
    with pytest.raises(ValueError):
        _ctx.set_profile('nope')
    assert _ctx.get_profile() == 'debug'
    _ctx.reset_session()
    assert _ctx.get_profile() == 'roadmap-work'


def test_estimate_tokens_matches_engine_convention():
    assert _ctx.estimate_tokens('') == 1
    assert _ctx.estimate_tokens('abcd' * 10) == 10


# --- unit: подбор, приоритет, лимит ---

def test_preview_read_only_lists_files_with_tokens():
    prev = _ctx.preview(profile='minimal')
    assert prev['read_only'] is True
    assert prev['profile'] == 'minimal'
    assert prev['current'] == 'roadmap-work'
    paths = {f['path'] for f in prev['files'] if f['included']}
    assert paths == {'README.md', 'docs/HANDOFF.md', 'docs/ARCHITECTURE.md'}
    for f in prev['files']:
        assert f['tokens'] == max(1, f['chars'] // 4)
    assert prev['total_tokens'] == sum(f['tokens'] for f in prev['files'] if f['included'])
    assert prev['total_tokens'] <= prev['max_tokens']


def test_preview_does_not_mutate_session():
    _ctx.preview(profile='debug')
    assert _ctx.get_profile() == 'roadmap-work'


def test_priority_docs_before_code_before_rest():
    entries, budget, name = _ctx.select_files(profile='debug')
    assert name == 'debug'
    tiers = [e['tier'] for e in entries]
    assert tiers == sorted(tiers)
    assert any(e['path'] == 'docs/HANDOFF.md' and e['tier'] == 0 for e in entries)
    assert any(e['path'] == 'core/voice/loop.py' and e['tier'] == 1 for e in entries)


def test_budget_drops_low_priority_and_truncates():
    entries, budget, _ = _ctx.select_files(profile='debug', max_tokens=600)
    assert budget == 600
    included = [e for e in entries if e['included']]
    assert sum(e['tokens'] for e in included) <= budget
    big = next(e for e in entries if e['path'] == 'docs/BIG.md')
    assert big['included'] and big['truncated'] and big['tokens'] <= budget
    voice = next(e for e in entries if e['path'] == 'docs/VOICE.md')
    assert not voice['included'] and voice['reason'] == 'budget'
    low = [e for e in entries if not e['included']]
    high = [e for e in included]
    assert all(e['tier'] >= min(h['tier'] for h in high) for e in low)


def test_truncation_marker_in_build():
    built = _ctx.build_context(profile='debug', max_tokens=600)
    assert built['read_only'] is True
    trunc = [f for f in built['files'] if f['truncated']]
    assert trunc
    assert _ctx.TRUNC_MARKER.strip() in built['context']
    assert built['tokens'] == max(1, built['chars'] // 4)


def test_query_scoring_boosts_matching_file():
    plain, _, _ = _ctx.select_files(profile='debug')
    boosted, _, _ = _ctx.select_files(profile='debug', query='voice loop ASR')
    by_path = {e['path']: e['score'] for e in boosted}
    plain_by_path = {e['path']: e['score'] for e in plain}
    assert by_path['core/voice/loop.py'] > plain_by_path['core/voice/loop.py']
    assert by_path['docs/VOICE.md'] > 0


def test_rag_ranker_hook_affects_selection_only():
    def ranker(query, rels):
        return {'core/voice/loop.py': 100.0}
    _ctx.set_ranker(ranker)
    entries, _, _ = _ctx.select_files(profile='debug', query='anything', max_tokens=600)
    first_code = next(e for e in entries if e['tier'] == 1)
    assert first_code['path'] == 'core/voice/loop.py'
    built = _ctx.build_context(profile='debug', query='anything', max_tokens=600)
    assert 'return "voice"' in built['context']
    _ctx.set_ranker(None)


def test_security_allowlist_excludes_secrets_configs_and_traversal():
    entries, _, _ = _ctx.select_files(profile='debug')
    paths = {e['path'] for e in entries}
    assert 'settings.json' not in paths
    assert not any(p.startswith('data/') for p in paths)
    assert not any('secrets' in p for p in paths)
    assert not any('..' in p for p in paths)
    cands = _ctx.iter_candidates()
    assert not any(p.startswith('data/') or p == 'settings.json' for p in cands)


def test_unknown_profile_raises():
    with pytest.raises(ValueError):
        _ctx.preview(profile='nope')
    with pytest.raises(ValueError):
        _ctx.build_context(profile='nope')


def test_build_context_shape_like_bootstrap():
    built = _ctx.build_context(profile='roadmap-work')
    assert built['read_only'] is True
    assert built['profile'] == 'roadmap-work'
    assert isinstance(built['context'], str) and 'CONTEXT FILE' in built['context']
    assert 'План R-113' in built['context']
    assert {k for k in ('files', 'chars', 'tokens', 'max_tokens')} <= set(built)


# --- e2e REST ---

def test_router_registered():
    from api.routes_context import router
    paths = {r.path for r in router.routes}
    for p in ('/api/context', '/api/context/profiles', '/api/context/current',
              '/api/context/preview', '/api/context/build', '/api/context/profile'):
        assert p in paths, p
    init = open(os.path.join(BASE, 'api', '__init__.py'), encoding='utf-8').read()
    assert 'context_router' in init.split('ALL_ROUTERS = ')[1]


def test_read_only_endpoints_without_origin(client):
    for url in ('/api/context', '/api/context/profiles', '/api/context/current',
                '/api/context/preview?profile=minimal', '/api/context/build?profile=voice'):
        r = client.get(url)
        assert r.status_code == 200, url
        assert r.json()['success'] is True, url
    r = client.get('/api/context/preview', params={'profile': 'nope'})
    assert r.status_code == 400 and r.json()['code'] == 'unknown_profile'
    prev = client.get('/api/context/preview', params={'profile': 'minimal'}).json()['preview']
    assert prev['read_only'] is True and prev['profile'] == 'minimal'
    paths = {f['path'] for f in prev['files'] if f['included']}
    assert 'docs/HANDOFF.md' in paths and 'core/voice/loop.py' not in paths


def test_set_profile_requires_origin(client):
    r = client.post('/api/context/profile', json={'profile': 'debug'})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    r = client.post('/api/context/profile', json={'profile': 'debug'},
                    headers={'Origin': 'http://evil.example', 'Sec-Fetch-Site': 'cross-site'})
    assert r.status_code == 403
    assert _ctx.get_profile() == 'roadmap-work'


def test_set_profile_origin_guarded_flow(client):
    r = client.post('/api/context/profile', json={'profile': 'nope'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'unknown_profile'
    r = client.post('/api/context/profile', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'profile_required'
    r = client.post('/api/context/profile', json={'profile': 'voice'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data['success'] is True and data['profile'] == 'voice'
    assert data['preview']['profile'] == 'voice'
    r = client.get('/api/context/current')
    assert r.json()['profile'] == 'voice'
    _ctx.reset_session()


def test_mutating_route_in_security_audit(client):
    audit = audit_mutating_routes(build_app())
    paths = {m['path'] for m in audit['mutating_api']}
    assert '/api/context/profile' in paths
