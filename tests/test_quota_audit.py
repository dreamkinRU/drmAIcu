# -*- coding: utf-8 -*-
"""lane19 QUOTA-AUDIT (issue #144, §8.6): R-090 / QUOTA-01 — аудит лимитов/ошибок провайдеров.

- classify_response(): единый разбор 429/401/402/quota/rate-limit из HTTP-ответов (status + body +
  headers Retry-After / x-ratelimit-*) -> quota_exhausted|auth_failed|rate_limited|server_error|unknown;
  fail-closed: неизвестная ошибка -> unknown, is_quota=False (НЕ считается quota);
- record_error()/error_audit() в core/router/quota.py: daily/weekly счётчики, окна (UTC day / ISO week),
  источник (source), персистентность quota.json (envelope §8.1), no-secrets (SEC-02), OBS router.quota.error;
- remaining() содержит audit; REST /api/providers/quota-audit* (+record, origin-guard 403 без Origin),
  /api/providers/profiles несёт quota_audit; POST /api/providers/ping пишет recorded ошибки (fake 429);
- UI-wiring: ProvidersTab.tsx badges + types.

Без реальных облачных вызовов (аудит — по recorded ответам; fake-server на loopback).

Запуск: python -m pytest tests/test_quota_audit.py -q
"""
import io
import json
import os
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import core.obs as obs  # noqa: E402
import core.router as R  # noqa: E402
from core.router.quota import (ERROR_AUTH_FAILED, ERROR_CLASSES, ERROR_QUOTA_EXHAUSTED,  # noqa: E402
                               ERROR_RATE_LIMITED, ERROR_SERVER_ERROR, ERROR_UNKNOWN,
                               QUOTA_ERROR_CLASSES, QuotaTracker, classify_response)
from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402

T0 = 1_800_000_000.0  # фиксированный now (UTC)
MON1 = datetime(2027, 1, 4, tzinfo=timezone.utc).timestamp()  # понедельник, ISO week 2027-W01
GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


@pytest.fixture()
def qenv(tmp_path):
    obs.reset()
    R.configure(str(tmp_path))
    yield R.get_quota_tracker(), tmp_path
    R.reset()
    obs.reset()


# ---------------------------------------------------------------- classify_response (единый разбор)

def test_classify_429_quota_body_is_quota_exhausted():
    c = classify_response(429, None, {'error': {'message': 'insufficient_quota', 'code': 'insufficient_quota'}})
    assert c['class'] == ERROR_QUOTA_EXHAUSTED and c['is_quota'] is True and c['status_code'] == 429


def test_classify_429_plain_is_rate_limited():
    c = classify_response(429, None, {'error': {'message': 'slow down'}})
    assert c['class'] == ERROR_RATE_LIMITED and c['is_quota'] is True


def test_classify_429_headers_retry_after_and_ratelimit():
    c = classify_response(429, {'Retry-After': '30', 'X-RateLimit-Remaining': '0', 'X-RateLimit-Limit': '100'},
                          {'error': {'message': 'Rate limit reached'}})
    assert c['class'] == ERROR_RATE_LIMITED
    assert c['retry_after_sec'] == 30
    assert c['rate_limit'] == {'remaining': 0, 'limit': 100, 'reset_sec': None}


def test_classify_401_403_auth_failed_not_quota():
    assert classify_response(401, None, {'error': {'message': 'Invalid API key'}})['class'] == ERROR_AUTH_FAILED
    assert classify_response(403)['class'] == ERROR_AUTH_FAILED
    assert classify_response(401)['is_quota'] is False


def test_classify_402_quota_exhausted():
    c = classify_response(402, None, {'error': {'message': 'Payment Required'}})
    assert c['class'] == ERROR_QUOTA_EXHAUSTED and c['is_quota'] is True


def test_classify_5xx_server_error_not_quota():
    assert classify_response(500)['class'] == ERROR_SERVER_ERROR
    assert classify_response(503)['is_quota'] is False


def test_classify_body_only_status_200_quota():
    c = classify_response(200, None, {'error': {'type': 'insufficient_quota', 'message': 'quota exceeded for today'}})
    assert c['class'] == ERROR_QUOTA_EXHAUSTED and c['is_quota'] is True


def test_classify_error_text_rate_limit():
    assert classify_response(None, None, None, error='Too many requests')['class'] == ERROR_RATE_LIMITED


def test_classify_header_only_remaining_zero():
    c = classify_response(None, {'x-ratelimit-remaining': '0'}, None)
    assert c['class'] == ERROR_RATE_LIMITED and c['is_quota'] is True


def test_fail_closed_unknown_is_not_quota():
    c = classify_response(418, None, {'message': 'teapot'})
    assert c['class'] == ERROR_UNKNOWN and c['is_quota'] is False
    c2 = classify_response(None, None, None, error='TimeoutError: timed out')
    assert c2['class'] == ERROR_UNKNOWN and c2['is_quota'] is False
    assert ERROR_UNKNOWN not in QUOTA_ERROR_CLASSES
    assert set(ERROR_CLASSES) == {'quota_exhausted', 'auth_failed', 'rate_limited', 'server_error', 'unknown'}


def test_classify_detail_redacted_no_secrets():
    c = classify_response(401, {'Authorization': 'Bearer sk-live-123'}, {'error': {'message': 'bad token=sk-live-123 api_key: sk-live-123'}})
    assert 'sk-live-123' not in c['detail']
    assert c['rate_limit'] is None


# ---------------------------------------------------------------- record_error / счётчики / окна

def test_record_error_counters_day_week_source(qenv):
    q, _ = qenv
    q.record_error('groq', status_code=429, headers={'Retry-After': '30'}, body={'error': {'message': 'insufficient_quota'}}, source='ping', now=T0)
    q.record_error('groq', status_code=429, body='rate limit', source='ping', now=T0)
    r = q.record_error('groq', status_code=401, body={'error': {'message': 'unauthorized'}}, source='api', now=T0)
    assert r['ok'] and r['saved'] and r['class'] == 'auth_failed' and r['is_quota'] is False
    au = r['audit']
    assert au['total'] == 3 and au['by_class'] == {'quota_exhausted': 1, 'rate_limited': 1, 'auth_failed': 1}
    assert au['day']['total'] == 3 and au['day']['quota_events'] == 2 and au['day']['date'] == '2027-01-15'
    assert au['week']['total'] == 3 and au['week']['quota_events'] == 2 and au['week']['week'] == '2027-W02'
    assert au['sources'] == {'ping': 2, 'api': 1}
    assert au['last']['class'] == 'auth_failed' and au['last']['status_code'] == 401 and au['last']['source'] == 'api'


def test_day_window_resets_but_total_keeps(qenv):
    q, _ = qenv
    q.record_error('groq', status_code=429, body='quota', now=T0)
    au = q.error_audit('groq', now=T0 + 86400)
    assert au['total'] == 1 and au['day']['total'] == 0 and au['day']['quota_events'] == 0
    assert au['day']['date'] == '2027-01-16'


def test_week_window_resets_on_iso_week_change(qenv):
    q, _ = qenv
    q.record_error('groq', status_code=429, body='quota', now=MON1)
    au_same = q.error_audit('groq', now=MON1 + 3600)
    assert au_same['week']['week'] == '2027-W01' and au_same['week']['total'] == 1
    au_next = q.error_audit('groq', now=MON1 + 7 * 86400)
    assert au_next['week']['week'] == '2027-W02' and au_next['week']['total'] == 0 and au_next['total'] == 1


def test_remaining_exposes_audit(qenv):
    q, _ = qenv
    q.record_error('openrouter', status_code=429, body={'error': {'message': 'Rate limit'}}, source='ping', now=T0)
    rem = q.remaining('openrouter', now=T0)
    assert rem['audit']['last']['class'] == 'rate_limited'
    assert rem['audit']['day']['quota_events'] == 1 and rem['audit']['total'] == 1


def test_error_audit_all_lists_known_providers(qenv):
    q, _ = qenv
    q.record_error('gemini', status_code=429, body='quota', now=T0)
    allv = q.error_audit(now=T0)
    pids = {a['provider'] for a in allv}
    assert {'groq', 'openrouter', 'gemini', 'huggingface', 'together'} <= pids
    one = q.error_audit('gemini', now=T0)
    assert one['provider'] == 'gemini' and one['total'] == 1


def test_persistence_and_no_secrets(qenv):
    q, tmp = qenv
    q.record_error('groq', status_code=429,
                   headers={'Retry-After': '45', 'Authorization': 'Bearer sk-secret-999', 'X-RateLimit-Remaining': '0'},
                   body={'error': {'message': 'Rate limit exceeded, token=sk-secret-999'}}, source='ping', now=T0)
    path = os.path.join(str(tmp), 'data', 'router', 'quota.json')
    raw = open(path, encoding='utf-8').read()
    assert 'sk-secret-999' not in raw and 'Bearer' not in raw and 'authorization' not in raw.lower()
    data = json.loads(raw)
    assert data['owner'] == 'core/router' and data['schema_version'] == 1
    au = data['data']['providers']['groq']['audit']
    assert au['last']['class'] == 'rate_limited' and au['last']['retry_after_sec'] == 45
    assert au['day']['quota_events'] == 1
    q2 = QuotaTracker(os.path.join(str(tmp), 'data', 'router'))
    au2 = q2.error_audit('groq', now=T0)
    assert au2['total'] == 1 and au2['last']['retry_after_sec'] == 45 and au2['sources'] == {'ping': 1}


def test_obs_counter_and_event(qenv):
    q, _ = qenv
    q.record_error('groq', status_code=429, body={'error': {'message': 'insufficient_quota'}}, source='test', now=T0)
    counters = obs.snapshot_metrics()['counters']
    assert counters.get('router.quota.error:class=quota_exhausted,provider=groq') == 1
    evs = obs.query(kind='router.quota.error')
    assert evs and evs[-1]['fields'].get('err_class') == 'quota_exhausted' and evs[-1]['fields'].get('is_quota') is True
    assert evs[-1]['level'] == 'warning'


# ---------------------------------------------------------------- REST e2e (TestClient, без облака)

class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def _build_app():
    app = FastAPI(title='drmAIcu quota-audit e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture()
def client(tmp_path):
    obs.reset()
    R.configure(str(tmp_path))
    yield TestClient(_build_app(), base_url='http://localhost:8080'), tmp_path
    R.reset()
    obs.reset()


def test_rest_quota_audit_get(client):
    c, _ = client
    r = c.get('/api/providers/quota-audit')
    assert r.status_code == 200
    j = r.json()
    assert j['success'] and isinstance(j['audit'], list)
    assert {'groq', 'openrouter', 'gemini', 'huggingface', 'together'} <= {a['provider'] for a in j['audit']}
    r1 = c.get('/api/providers/quota-audit/groq')
    assert r1.status_code == 200 and r1.json()['audit']['provider'] == 'groq'


def test_rest_record_requires_origin_and_records(client):
    c, _ = client
    body = {'provider': 'groq', 'status_code': 429, 'headers': {'Retry-After': '12'},
            'body': {'error': {'message': 'insufficient_quota'}}, 'source': 'test'}
    r = c.post('/api/providers/quota-audit/record', json=body)
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    r = c.post('/api/providers/quota-audit/record', json=body, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    j = r.json()
    assert j['success'] and j['class'] == 'quota_exhausted' and j['is_quota'] is True and j['retry_after_sec'] == 12
    r1 = c.get('/api/providers/quota-audit/groq')
    au = r1.json()['audit']
    assert au['total'] == 1 and au['day']['total'] == 1 and au['day']['quota_events'] == 1
    assert au['last']['class'] == 'quota_exhausted' and au['sources'] == {'test': 1}
    r400 = c.post('/api/providers/quota-audit/record', json={'status_code': 500}, headers=GOOD_ORIGIN)
    assert r400.status_code == 400


def test_rest_profiles_carry_quota_audit(client):
    c, _ = client
    c.post('/api/providers/quota-audit/record', headers=GOOD_ORIGIN,
           json={'provider': 'groq', 'status_code': 401, 'body': {'error': {'message': 'unauthorized'}}, 'source': 'ping'})
    r = c.get('/api/providers/profiles?probe=false&timeout=0.5')
    assert r.status_code == 200
    j = r.json()
    assert j['success'] and isinstance(j['quota_audit'], list)
    row = next(p for p in j['providers'] if p['id'] == 'groq')
    assert row['quota_audit']['last']['class'] == 'auth_failed'
    assert row['quota_audit']['day']['total'] == 1 and row['quota_audit']['day']['quota_events'] == 0


class _Fake429Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({'error': {'message': 'Rate limit reached for requests', 'type': 'rate_limit'}}).encode()
        self.send_response(429)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Retry-After', '30')
        self.send_header('X-RateLimit-Remaining', '0')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope='module')
def fake_429_server():
    srv = ThreadingHTTPServer(('127.0.0.1', 0), _Fake429Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield 'http://127.0.0.1:%d' % srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def test_ping_records_429_into_audit(client, fake_429_server):
    c, _ = client
    r = c.post('/api/providers/ping', headers=GOOD_ORIGIN,
               json={'providers': [{'id': 'fakeprov', 'url': fake_429_server}]})
    assert r.status_code == 200
    st = r.json()['statuses']['fakeprov']
    assert st['online'] is False and '429' in st['error']
    au = c.get('/api/providers/quota-audit/fakeprov').json()['audit']
    assert au['last']['class'] == 'rate_limited' and au['last']['is_quota'] is True
    assert au['last']['retry_after_sec'] == 30 and au['last']['source'] == 'ping'
    assert au['day']['quota_events'] == 1 and au['sources'] == {'ping': 1}


# ---------------------------------------------------------------- UI / wiring контракты

def _read(rel):
    return io.open(os.path.join(BASE, rel), encoding='utf-8', newline='').read()


def test_ui_wiring_contract():
    tsx = _read('src/components/tabs/ProvidersTab.tsx')
    for token in ('quotaAuditBadge', 'R-090 QUOTA-AUDIT', 'quota_audit', 'QUOTA', 'RATE-LIMIT', 'AUTH'):
        assert token in tsx, f'ProvidersTab.tsx: нет {token!r}'
    types = _read('src/types/index.ts')
    for t in ('QuotaErrorClass', 'ProviderQuotaAudit', 'ProvidersQuotaAuditResponse', 'QuotaAuditLast'):
        assert t in types, f'types/index.ts: нет {t}'
    routes = _read('api/routes_providers.py')
    for ep in ('/api/providers/quota-audit', '/api/providers/quota-audit/{provider}', '/api/providers/quota-audit/record'):
        assert ep in routes, f'routes_providers.py: нет {ep}'
    quota = _read('core/router/quota.py')
    for fn in ('def classify_response', 'def record_error', 'def error_audit', 'QUOTA_ERROR_CLASSES'):
        assert fn in quota, f'quota.py: нет {fn}'
