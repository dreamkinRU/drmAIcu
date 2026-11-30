# -*- coding: utf-8 -*-
"""lane49 R-172 ROUTER-PROFILES (issue #198): presets private/balanced/vibe_coding в core/router/profiles.py.

- list_profiles: 3 preseta + active; select — WRITE: confirmation token (single-use, TTL 15 мин), запись preset в data/router/policy.json (atomic), hot-reload по mtime (как R-118);
- fail-closed: невалидный preset → invalid_profile (state не меняется), corrupt policy.json → defaults;
- private — deny-by-default (no_cloud не отключается allow_cloud task'а); vibe_coding — code → local.coder first (ADR-12/§12.1), trace «почему выбрана модель» (profile=... в reason);
- obs событие router.profile.selected с correlation_id;
- REST e2e: GET /api/router/profiles read-only (без Origin — 200), POST /api/router/profile/select без Origin → 403 origin-guard, с loopback-Origin → 409 confirmation_required → token → 200.

Запуск: python -m pytest tests/test_lane49_router_profiles.py -q
"""
import json
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core import obs as _obs  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
from core.router import matrix  # noqa: E402
from core.router import policy as rpol  # noqa: E402
from core.router import profiles as rprof  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


@pytest.fixture()
def base(tmp_path, monkeypatch):
    monkeypatch.setattr(rpol, '_base', lambda: str(tmp_path))
    monkeypatch.setattr(rprof, '_base', lambda: str(tmp_path))
    monkeypatch.setattr(matrix, '_default_base', lambda: str(tmp_path))
    rpol._cache['mtime'] = None
    matrix._allow_cloud_cache['mtime'] = None
    return tmp_path


def _select(base, pid, token=None, cid='lane49-test'):
    return rprof.select_profile(pid, confirmation_token=token, base=base, correlation_id=cid)


def _confirm(base, pid):
    r = _select(base, pid)
    assert r['code'] == 'confirmation_required' and r.get('confirmation_id')
    return r['confirmation_id']


# ---------------------------------------------------------------- unit: presets / select / hot-reload

def test_profiles_list_three_presets_active_none(base):
    lp = rprof.list_profiles(base)
    assert {p['id'] for p in lp['profiles']} == {'private', 'balanced', 'vibe_coding'}
    assert lp['active'] is None
    assert lp['policy']['schema'] == 1
    pr = next(p for p in lp['profiles'] if p['id'] == 'private')
    assert pr['no_cloud'] is True and pr['allow_cloud'] is False and pr['chain'] == ['local']
    vc = next(p for p in lp['profiles'] if p['id'] == 'vibe_coding')
    assert vc['preferred_provider_by_kind'] == {'code': 'local.coder'}


def test_select_requires_token_then_applies_and_hot_reloads(base):
    r1 = _select(base, 'balanced')
    assert r1['code'] == 'confirmation_required' and not r1['success']
    cid = r1['confirmation_id']
    r2 = _select(base, 'balanced', token=cid)
    assert r2['success'] and r2['active'] == 'balanced'
    # policy.json записан atomically, active_profile в envelope state
    raw = json.loads(rpol.policy_path(base=base) and open(rpol.policy_path(base=base), encoding='utf-8').read())
    assert raw['active_profile'] == 'balanced' and raw['no_cloud'] is False and raw['schema'] == 1
    # hot-reload по mtime (как R-118): load_policy перечитывает
    rpol._cache['mtime'] = None
    assert rpol.load_policy(base)['active_profile'] == 'balanced'
    assert rprof.active_profile(base) == 'balanced'
    # obs событие с correlation_id
    evs = _obs.query(kind='router.profile.selected', correlation_id='lane49-test')
    assert evs and evs[-1]['fields'].get('profile') == 'balanced'


def test_select_token_single_use(base):
    cid = _confirm(base, 'private')
    r = _select(base, 'private', token=cid)
    assert r['success'] and r['active'] == 'private'
    r2 = _select(base, 'private', token=cid)  # повторное использование — отклонено
    assert r2['code'] == 'confirmation_invalid' and not r2['success']


def test_select_invalid_profile_fail_closed(base):
    r = _select(base, 'no-such-profile')
    assert r['code'] == 'invalid_profile' and not r['success']
    r2 = _select(base, 'no-such-profile', token='whatever')
    assert r2['code'] == 'invalid_profile'
    assert rprof.active_profile(base) is None
    assert not os.path.exists(rpol.policy_path(base=base))


def test_hot_reload_external_mtime_change(base):
    cid = _confirm(base, 'balanced')
    assert _select(base, 'balanced', token=cid)['success']
    # внешнее ручное редактирование policy.json → перечитывание по mtime
    path = rpol.policy_path(base=base)
    data = json.loads(open(path, encoding='utf-8').read())
    data['active_profile'] = 'private'
    data['no_cloud'] = True
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f)
    mt = os.path.getmtime(path)
    os.utime(path, (mt + 5, mt + 5))
    assert rpol.load_policy(base)['active_profile'] == 'private'


def test_corrupt_policy_fail_closed_defaults(base):
    path = rpol.policy_path(base=base)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write('{"schema": 99}')
    rpol._cache['mtime'] = None
    p = rpol.load_policy(base)
    assert p['schema'] == 1 and p['active_profile'] is None and p['no_cloud'] is None
    # select поверх corrupt — восстанавливает валидный state
    cid = _confirm(base, 'vibe_coding')
    assert _select(base, 'vibe_coding', token=cid)['success']
    assert rpol.load_policy(base)['active_profile'] == 'vibe_coding'


# ---------------------------------------------------------------- unit: применение профилей к task/matrix

def test_private_profile_deny_by_default(base):
    cid = _confirm(base, 'private')
    assert _select(base, 'private', token=cid)['success']
    rpol._cache['mtime'] = None
    # явный allow_cloud=True в task НЕ снимает no-cloud у private (deny-by-default)
    t = rpol.apply_to_task({'kind': 'chat', 'allow_cloud': True}, base=base)
    assert t['allow_cloud'] is False and t['profile'] == 'private'
    m = matrix.get_matrix()
    sim = m.simulate({'kind': 'chat'})
    assert sim['decision']['provider'] in matrix.LOCAL_PROVIDERS
    assert 'profile=private' in sim['decision']['reason']


def test_balanced_profile_allows_cloud_fallback(base):
    cid = _confirm(base, 'balanced')
    assert _select(base, 'balanced', token=cid)['success']
    rpol._cache['mtime'] = None
    t = rpol.apply_to_task({'kind': 'chat'}, base=base)
    assert t.get('allow_cloud') is not False and t['profile'] == 'balanced'


def test_vibe_coding_prefers_local_coder_first(base):
    cid = _confirm(base, 'vibe_coding')
    assert _select(base, 'vibe_coding', token=cid)['success']
    rpol._cache['mtime'] = None
    t = rpol.apply_to_task({'kind': 'code'}, base=base)
    assert t['preferred_provider'] == 'local.coder' and t['profile'] == 'vibe_coding'
    m = matrix.get_matrix()
    sim = m.simulate({'kind': 'code'})
    dec = sim['decision']
    assert dec['provider'] in matrix.LOCAL_PROVIDERS and 'coder' in dec['model']
    assert 'profile=vibe_coding' in dec['reason']
    # переключение на balanced снимает preferred (replace, не merge)
    cid2 = _confirm(base, 'balanced')
    assert _select(base, 'balanced', token=cid2)['success']
    rpol._cache['mtime'] = None
    t2 = rpol.apply_to_task({'kind': 'code'}, base=base)
    assert not t2.get('preferred_provider')


# ---------------------------------------------------------------- e2e REST (origin-guard)

class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def _build_app():
    app = FastAPI(title='drmAIcu lane49 router-profiles e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


def test_api_profiles_get_read_only_and_select_origin_guard(base):
    client = TestClient(_build_app(), base_url='http://localhost:8080')
    # read-only GET — без Origin, 200
    r = client.get('/api/router/profiles')
    assert r.status_code == 200 and r.json()['success'] is True
    assert {p['id'] for p in r.json()['profiles']} == {'private', 'balanced', 'vibe_coding'}
    assert r.json()['active'] is None
    # mutating POST без Origin → 403 origin-guard (SEC-01)
    r = client.post('/api/router/profile/select', json={'profile': 'private'})
    assert r.status_code == 403
    # с loopback-Origin: без token → 409 confirmation_required
    r = client.post('/api/router/profile/select', json={'profile': 'private'}, headers=GOOD_ORIGIN)
    assert r.status_code == 409 and r.json()['code'] == 'confirmation_required'
    cid = r.json()['confirmation_id']
    # невалидный preset → 400 fail-closed
    r = client.post('/api/router/profile/select', json={'profile': 'nope'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'invalid_profile'
    # single-use token → 200, active применён
    r = client.post('/api/router/profile/select', json={'profile': 'private', 'confirmation_token': cid}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True and r.json()['active'] == 'private'
    # повтор token → 422
    r = client.post('/api/router/profile/select', json={'profile': 'private', 'confirmation_token': cid}, headers=GOOD_ORIGIN)
    assert r.status_code == 422 and r.json()['code'] == 'confirmation_invalid'
    # GET видит active (hot-reload)
    r = client.get('/api/router/profiles')
    assert r.json()['active'] == 'private'
    # route/default отражает профиль
    r = client.get('/api/router/route/default?kind=chat')
    assert r.status_code == 200 and r.json().get('profile') == 'private'
