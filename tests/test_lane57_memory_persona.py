# -*- coding: utf-8 -*-
"""lane57 R-178 MEMORY-PERSONA (issue #206, wave 9 §9.4): тесты core/memory/profiles.py + api/routes_memory.py.

Unit: CRUD профилей (create/update/get/delete, default не удаляется), привязка к сессии (bind/set_active,
persona_for_session — применяется к новым сессиям), envelope fail-closed (CORRUPT/UNKNOWN_SCHEMA -> default,
запись запрещена, backup .bak), redaction в export (scan_for_secrets, без путей к проекту), import fail-closed
на unknown schema + roundtrip, TTL per-fact (expired не в контексте, purge_expired, ручной forget).
E2E REST (тот же wiring, что в main.py: FastAPI + local_origin_guard + ALL_ROUTERS, TestClient):
GET /api/memory/profiles и /api/memory/export — 200 без Origin; POST /api/memory/profile|import|forget —
403 без Origin, confirmation_required без token, 409 на forged/reuse, 200 applied с валидным single-use token.

Запуск: python -m pytest tests/test_lane57_memory_persona.py -q
"""
import json
import os
import sys
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import core.memory as mem  # noqa: E402
from core.memory import profiles  # noqa: E402
from core import obs  # noqa: E402
from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard, audit_mutating_routes  # noqa: E402
import api.routes_memory as routes_memory  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

SECRET_TOKEN = 'sk-abcdef1234567890abcdef12345'


def build_app():
    app = FastAPI(title='drmAIcu lane57 memory-persona e2e')
    app.middleware('http')(local_origin_guard)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return app


@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(mem, '_base', lambda: str(tmp_path))
    monkeypatch.setattr(profiles, '_base', lambda: str(tmp_path))
    monkeypatch.setattr(routes_memory, '_CONFIRMATIONS', None)
    obs.reset()
    yield tmp_path


def _confirm(client, path, body):
    """Двухшаговый WRITE: без token -> confirmation_required, затем apply с single-use token."""
    r1 = client.post(path, json=body, headers=GOOD_ORIGIN)
    assert r1.status_code == 200 and r1.json()['status'] == 'confirmation_required'
    token = r1.json()['confirmation']['id']
    r2 = client.post(path, json={**body, 'confirmation_token': token}, headers=GOOD_ORIGIN)
    return r2, token


# --- unit: CRUD профилей и привязка к сессии ---

def test_profile_crud_and_session_binding():
    r = profiles.create_profile('dev', persona='Ты senior-разработчик', prefs={'lang': 'ru'}, styles={'tone': 'brief'})
    assert r['ok'] and r['profile']['id'] and r['profile']['name'] == 'dev'
    pid = r['profile']['id']
    u = profiles.update_profile(pid, persona='Ты кодер', prefs={'lang': 'en'})
    assert u['ok'] and u['profile']['persona'] == 'Ты кодер' and u['profile']['prefs'] == {'lang': 'en'}
    assert profiles.get_profile(pid)['name'] == 'dev'
    lst = profiles.list_profiles()
    assert lst['state'] == 'OK' and {p['name'] for p in lst['profiles']} >= {'default', 'dev'}
    assert lst['active_profile'] == 'default'  # default активен до bind
    b = profiles.set_active_profile(pid)
    assert b['ok'] and b['session_id'] and b['profile_id'] == pid
    lst2 = profiles.list_profiles()
    assert lst2['active_profile'] == pid
    assert [p for p in lst2['profiles'] if p['id'] == pid][0]['is_active'] is True
    # persona применяется к новой сессии
    p = profiles.persona_for_session(b['session_id'])
    assert p['ok'] and p['profile_id'] == pid
    assert 'Ты кодер' in p['prompt'] and 'lang: en' in p['prompt'] and 'style tone: brief' in p['prompt']
    p2 = profiles.persona_for_session('brand-new-session')
    assert p2['profile_id'] == pid  # активная привязка действует на новые сессии
    # default и active не удаляются
    assert profiles.delete_profile('default')['ok'] is False
    assert profiles.delete_profile(pid)['ok'] is False
    profiles.bind_session(session_id='s-old', profile_id='default')
    d = profiles.delete_profile(pid)
    assert d['ok'] and d['removed'] == pid
    assert profiles.get_profile(pid) is None


def test_envelope_state_and_backup():
    profiles.create_profile('dev')
    path = profiles.profiles_path()
    raw = json.load(open(path, encoding='utf-8'))
    assert raw['owner'] == 'core/memory/profiles' and raw['schema_version'] == 1 and 'profiles' in raw['data']
    profiles.update_profile(profiles.list_profiles()['profiles'][-1]['id'], persona='v2')
    assert os.path.exists(path + '.bak')  # backup перед перезаписью (память не теряется)


def test_envelope_fail_closed_unknown_schema_and_corrupt():
    path = profiles.profiles_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'owner': 'core/memory/profiles', 'schema_version': 99, 'data': {}}, f)
    lst = profiles.list_profiles()
    assert lst['state'] == 'UNKNOWN_SCHEMA' and [p['name'] for p in lst['profiles']] == ['default']  # fail-closed -> default
    r = profiles.create_profile('nope')
    assert r['ok'] is False and r['code'] == 'state_fail_closed'  # запись запрещена (no downgrade)
    with open(path, 'w', encoding='utf-8') as f:
        f.write('{broken json')
    assert profiles.list_profiles()['state'] == 'CORRUPT'
    assert profiles.create_profile('nope2')['ok'] is False


# --- unit: TTL per-fact и забывание ---

def test_ttl_facts_not_in_context_and_purge():
    m1 = mem.remember('постоянный факт', tags=['core'])
    m2 = mem.remember('временный факт', ttl=60)
    assert m1['ok'] and m2['ok'] and m2['expires_at'] is not None
    now = time.time()
    assert len(mem.read_rows(now=now)) == 2
    s = mem.search_memory('временный', k=5)  # по текущему времени факт ещё активен
    assert any(r['id'] == m2['id'] for r in s['results'])
    future = now + 120
    active = mem.read_rows(now=future)  # TTL-expired не попадают в контекст
    assert [r['id'] for r in active] == [m1['id']]
    assert len(mem.list_memory()) == 2  # list по текущему времени — оба
    pr = mem.purge_expired(now=future)
    assert pr['ok'] and pr['removed'] == 1
    assert len(mem.read_rows(include_expired=True)) == 1
    r = profiles.forget_fact(m1['id'])
    assert r['ok'] and len(mem.read_rows(include_expired=True)) == 0
    assert profiles.forget_fact('nope')['ok'] is False


def test_set_fact_ttl():
    m = mem.remember('факт с ttl', ttl=60)
    r = mem.set_fact_ttl(m['id'], 0)  # <=0 — снять TTL
    assert r['ok'] and r['expires_at'] is None
    r = mem.set_fact_ttl(m['id'], 30)
    assert r['ok'] and r['expires_at'] is not None
    assert mem.set_fact_ttl('nope', 30)['ok'] is False


# --- unit: export redaction / import fail-closed ---

def test_export_redaction_no_secrets_no_paths(tmp_path):
    profiles.create_profile('dev', persona='работай', prefs={'api_key': 'super-secret-value-123'})
    mem.remember('мой токен %s никогда не экспортируется' % SECRET_TOKEN, tags=['secret'])
    ex = profiles.export_memory()
    assert ex['ok'] and ex['export']['format'] == 'drmaicu-memory-export' and ex['export']['version'] == 1
    raw = json.dumps(ex['export'], ensure_ascii=False)
    assert SECRET_TOKEN not in raw
    assert 'super-secret-value-123' not in raw
    from core.audit import scan_for_secrets
    assert scan_for_secrets(raw) == []
    assert str(tmp_path) not in raw  # без путей к проекту
    assert ex['redacted'] >= 1
    assert 'privacy_mode' in ex and 'scope' in ex and 'local' in ex['scope']


def test_import_rejects_bad_schema_fail_closed():
    for bad in ({'format': 'other', 'version': 1}, {'format': 'drmaicu-memory-export', 'version': 99},
                {'format': 'drmaicu-memory-export'}, 'not-a-dict', {'format': 'drmaicu-memory-export', 'version': 1, 'profiles': 'x', 'facts': []}):
        r = profiles.import_memory(bad)
        assert r['ok'] is False and r['code'] in ('invalid_schema',)
        assert profiles.list_profiles()['profiles']  # state не испорчен


def test_import_roundtrip(tmp_path):
    profiles.create_profile('dev', persona='кодер', prefs={'lang': 'ru'})
    mem.remember('факт для roundtrip', tags=['rt'], ttl=3600)
    ex = profiles.export_memory()['export']
    # «новая машина»: чистим state
    os.remove(profiles.profiles_path())
    os.remove(mem.memory_path())
    r = profiles.import_memory(ex)
    assert r['ok'] and r['imported_profiles'] == 2 and r['imported_facts'] == 1
    names = {p['name'] for p in profiles.list_profiles()['profiles']}
    assert names == {'default', 'dev'}
    facts = mem.list_memory()
    assert len(facts) == 1 and 'roundtrip' in facts[0]['text']
    # повторный import —事实 дубликаты skipped
    r2 = profiles.import_memory(ex)
    assert r2['ok'] and r2['imported_facts'] == 0 and r2['skipped'] == 1


# --- E2E REST ---

def test_router_registered_and_mutating_audited(client):
    from api.routes_memory import router
    paths = {r.path for r in router.routes}
    for p in ('/api/memory/list', '/api/memory/search', '/api/memory/remember', '/api/memory/forget',
              '/api/memory/profiles', '/api/memory/export', '/api/memory/profile', '/api/memory/import'):
        assert p in paths, p
    audit = audit_mutating_routes(build_app())
    mpaths = {m['path'] for m in audit['mutating_api']}
    assert {'/api/memory/profile', '/api/memory/import', '/api/memory/forget'} <= mpaths


def test_read_only_profiles_and_export_without_origin(client):
    r = client.get('/api/memory/profiles')
    assert r.status_code == 200 and r.json()['success'] is True
    assert any(p['name'] == 'default' for p in r.json()['profiles'])
    r = client.get('/api/memory/export')
    assert r.status_code == 200 and r.json()['success'] is True and r.json()['export']['format'] == 'drmaicu-memory-export'


def test_post_profile_requires_origin(client):
    r = client.post('/api/memory/profile', json={'name': 'dev'})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    r = client.post('/api/memory/profile', json={'name': 'dev'},
                    headers={'Origin': 'http://evil.example', 'Sec-Fetch-Site': 'cross-site'})
    assert r.status_code == 403
    assert profiles.list_profiles()['profiles'][0]['name'] == 'default'  # ничего не записано


def test_post_profile_confirmation_flow(client):
    r = client.post('/api/memory/profile', json={'name': 'dev', 'persona': 'кодер'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['status'] == 'confirmation_required'
    token = r.json()['confirmation']['id']
    assert r.json()['confirmation']['permission'] == 'write' and r.json()['confirmation']['expires_in'] == 900
    # forged token -> 409
    r = client.post('/api/memory/profile', json={'name': 'dev', 'persona': 'кодер', 'confirmation_token': 'forged'}, headers=GOOD_ORIGIN)
    assert r.status_code == 409 and r.json()['code'] == 'confirmation_invalid'
    # валидный token -> applied
    r = client.post('/api/memory/profile', json={'name': 'dev', 'persona': 'кодер', 'confirmation_token': token}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['status'] == 'applied' and r.json()['profile']['name'] == 'dev'
    pid = r.json()['profile']['id']
    # reuse -> 409 (single-use)
    r = client.post('/api/memory/profile', json={'name': 'dev', 'persona': 'кодер', 'confirmation_token': token}, headers=GOOD_ORIGIN)
    assert r.status_code == 409
    # set_active через confirmation
    r2, _ = _confirm(client, '/api/memory/profile', {'id': pid, 'set_active': True})
    assert r2.status_code == 200 and r2.json()['status'] == 'applied'
    g = client.get('/api/memory/profiles')
    assert g.json()['active_profile'] == pid
    g = client.get('/api/memory/profiles', params={'session_id': 'e2e-session'})
    assert g.json()['persona']['profile_id'] == pid and 'кодер' in g.json()['persona']['prompt']
    # bad request без name/id -> 400
    r = client.post('/api/memory/profile', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'bad_request'


def test_post_import_flow_and_bad_schema(client):
    mem.remember('e2e факт', ttl=3600)
    profiles.create_profile('dev', persona='p')
    exp = client.get('/api/memory/export').json()['export']
    # bad schema -> 400 без token (fail-closed, token не тратится)
    r = client.post('/api/memory/import', json={'payload': {'format': 'x', 'version': 1}}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'invalid_schema'
    # без token -> confirmation_required
    r = client.post('/api/memory/import', json={'payload': exp}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['status'] == 'confirmation_required'
    token = r.json()['confirmation']['id']
    r = client.post('/api/memory/import', json={'payload': exp, 'confirmation_token': token}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True and r.json()['imported_profiles'] >= 1


def test_post_forget_manual_ttl_and_guards(client):
    m = mem.remember('удалить меня', ttl=3600)
    # без Origin -> 403
    r = client.post('/api/memory/forget', json={'id': m['id']})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    # без id/expired -> 400
    r = client.post('/api/memory/forget', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 400
    # ручное удаление через token
    r2, _ = _confirm(client, '/api/memory/forget', {'id': m['id']})
    assert r2.status_code == 200 and r2.json()['success'] is True
    assert mem.list_memory() == []
    # unknown id -> 404
    r2, _ = _confirm(client, '/api/memory/forget', {'id': 'nope000000'})
    assert r2.status_code == 404
    # TTL-sweep: expired не виден в list, но purge удаляет из файла
    mem.remember('expired факт', ttl=1)
    time.sleep(1.05)
    assert mem.list_memory() == []  # expired уже не в контексте
    assert len(mem.read_rows(include_expired=True)) == 1
    r2, _ = _confirm(client, '/api/memory/forget', {'expired': True})
    assert r2.status_code == 200 and r2.json()['removed'] == 1
    assert mem.read_rows(include_expired=True) == []


def test_export_rest_no_secrets_and_metrics(client):
    mem.remember('секрет %s в памяти' % SECRET_TOKEN)
    r = client.get('/api/memory/export')
    assert r.status_code == 200
    assert SECRET_TOKEN not in r.text
    from core.audit import scan_for_secrets
    assert scan_for_secrets(r.text) == []
    assert r.json()['redacted'] >= 1
    # метрики OBS-01: memory.profile.* / memory.export / memory.forget.*
    _confirm(client, '/api/memory/profile', {'name': 'metrics'})
    mid = mem.remember('для метрик')['id']
    _confirm(client, '/api/memory/forget', {'id': mid})
    client.get('/api/memory/export')
    snap = obs.snapshot_metrics()
    counters = snap['counters']
    assert counters.get('memory.export', 0) >= 1
    assert counters.get('memory.profile.create', 0) >= 1
    assert counters.get('memory.forget.manual', 0) >= 1
    # large-export алерт: counter memory.export.large при превышении порога
    big = profiles.LARGE_EXPORT_BYTES + 10
    mem_rows = [{'id': uuid_id(i), 'text': 'x' * 1024, 'tags': [], 'ts': time.time()} for i in range(big // 1024 + 2)]
    mem.append_rows(mem_rows)
    ex = profiles.export_memory()
    assert ex['bytes'] > profiles.LARGE_EXPORT_BYTES
    snap2 = obs.snapshot_metrics()
    assert snap2['counters'].get('memory.export.large', 0) >= 1
    ev = obs.query(limit=50, kind='memory.export.large')
    assert ev and ev[-1]['level'] == 'warn'


def uuid_id(i):
    return ('%012x' % i)[:12]
