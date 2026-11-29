# -*- coding: utf-8 -*-
"""R-099 (lane29 PRIVACY, issue #159): privacy_mode — fail-closed запрет внешних вызовов + redaction секретов (SEC-02).

core/privacy.py (envelope STORAGE_CONTRACT state.json, fail-closed на unknown schema, journal redaction),
api/routes_privacy.py (read-only GET /api/privacy/status|journal + mutating POST /api/privacy/mode, origin-guard SEC-01),
хуки: core/router/failover.py (cloud hops исключены/блокируются ДО сети, guarded_base_url loopback-only),
core/mcp/transports.validate_mcp_url (non-loopback -> privacy reason).
Запуск: python -m pytest tests/test_privacy_mode.py -q
"""
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import main  # noqa: E402
from core import privacy as _priv  # noqa: E402
from core.router import failover as _fo  # noqa: E402
from core.mcp.transports import validate_mcp_url  # noqa: E402

GOOD = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

TEST_CATALOG = {
    'schema_version': 1,
    'providers': {
        'ollama': {'tier': 'local', 'models': [{'model': 'local-fast', 'free': True}]},
        'groq': {'tier': 'cloud', 'models': [{'model': 'groq-free', 'free': True}, {'model': 'groq-paid', 'free': False}]},
    },
}


@pytest.fixture()
def iso(tmp_path, monkeypatch):
    """Изоляция runtime-путей privacy + failover в tmp_path."""
    monkeypatch.setattr(_priv, 'DATA_DIR', str(tmp_path / 'privacy'))
    monkeypatch.setattr(_priv, 'STATE_PATH', str(tmp_path / 'privacy' / 'state.json'))
    monkeypatch.setattr(_priv, 'JOURNAL_PATH', str(tmp_path / 'privacy' / 'journal.jsonl'))
    monkeypatch.setattr(_fo, 'CONFIG_PATH', str(tmp_path / 'config.json'))
    monkeypatch.setattr(_fo, 'CONSENT_PATH', str(tmp_path / 'consent.json'))
    monkeypatch.setattr(_fo, 'JOURNAL_PATH', str(tmp_path / 'journal.jsonl'))
    monkeypatch.setattr(_fo, 'ROUTER_DIR', str(tmp_path))
    monkeypatch.setattr(_fo, '_matrix_lookup', lambda task=None: None)
    monkeypatch.setattr(_fo, '_matrix_record_result', lambda *a, **k: None)
    return tmp_path


@pytest.fixture()
def client():
    return TestClient(main.app, base_url='http://localhost:8080')


def make_router():
    return _fo.FailoverRouter(config={'cooldown_sec': 60, 'max_hops': 3}, catalog=TEST_CATALOG)


# --- core/privacy.py: check / toggle / fail-closed storage -------------------


def test_default_off_when_state_missing(iso):
    assert _priv.is_enabled() is False
    st = _priv.status()
    assert st['privacy_mode'] is False and st['external_calls'] == 'allowed' and st['storage_state'] == 'MISSING'


def test_set_mode_persists_storage_envelope(iso):
    st = _priv.set_mode(True, note='тест')
    assert st['privacy_mode'] is True and st['external_calls'] == 'blocked' and st['updated_at']
    raw = json.loads(open(_priv.STATE_PATH, encoding='utf-8').read())
    assert raw['owner'] == 'privacy' and raw['schema_version'] == 1 and raw['data']['privacy_mode'] is True
    assert _priv.is_enabled() is True
    assert _priv.set_mode(False)['privacy_mode'] is False
    assert _priv.is_enabled() is False
    jr = _priv.journal_read()
    assert [r['privacy_mode'] for r in jr if r.get('kind') == 'mode'] == [True, False]


def test_fail_closed_on_unknown_schema_no_downgrade(iso):
    os.makedirs(_priv.DATA_DIR, exist_ok=True)
    with open(_priv.STATE_PATH, 'w', encoding='utf-8') as f:
        json.dump({'owner': 'privacy', 'schema_version': 99, 'data': {'privacy_mode': False}}, f)
    before = open(_priv.STATE_PATH, encoding='utf-8').read()
    assert _priv.is_enabled() is True  # fail-closed: нечитаемое состояние трактуем как ON
    with pytest.raises(ValueError):
        _priv.set_mode(False)
    assert open(_priv.STATE_PATH, encoding='utf-8').read() == before  # no downgrade


def test_fail_closed_on_corrupt_state(iso):
    os.makedirs(_priv.DATA_DIR, exist_ok=True)
    with open(_priv.STATE_PATH, 'w', encoding='utf-8') as f:
        f.write('{broken')
    assert _priv.is_enabled() is True
    assert _priv.status()['storage_state'] == 'CORRUPT'


# --- guard_external / check_url_external --------------------------------------


def test_guard_external_raises_only_when_on(iso):
    _priv.guard_external('router', 'groq:free')  # off — no-op
    _priv.set_mode(True)
    with pytest.raises(_priv.PrivacyBlocked) as ei:
        _priv.guard_external('router', 'groq:free')
    assert ei.value.code == 'privacy_mode' and ei.value.kind == 'router'


def test_check_url_external_loopback_only_when_on(iso):
    assert _priv.check_url_external('https://api.mistral.ai/v1/chat') == (True, '')  # off
    _priv.set_mode(True)
    ok, why = _priv.check_url_external('https://api.mistral.ai/v1/chat')
    assert ok is False and 'privacy_mode' in why
    assert _priv.check_url_external('http://localhost:11434/api/tags')[0] is True
    assert _priv.check_url_external('http://127.0.0.1:11434/api/tags')[0] is True
    assert _priv.check_url_external('http://169.254.169.254/latest')[0] is False


# --- redaction (SEC-02, всегда) -----------------------------------------------


def test_redact_strips_secrets_always(iso):
    src = 'api_key=ghp_abc123 token=zzz789 Authorization: Bearer tok999 https://user:pass@example.com/x?access_token=qqq'
    out = _priv.redact(src)
    for secret in ('ghp_abc123', 'zzz789', 'tok999', 'pass@example.com', 'qqq'):
        assert secret not in out, secret
    assert '***' in out


def test_redact_obj_and_journal_redaction(iso):
    out = _priv.redact_obj({'api_key': 'k-secret', 'nested': {'token': 't-secret'}, 'note': 'plain token=abc'})
    assert out['api_key'] == '***' and out['nested']['token'] == '***'
    assert 't-secret' not in str(out) and 'abc' not in out['note'] and 'plain' in out['note']
    _priv.journal_append({'kind': 'probe', 'password': 'supersecret123', 'note': 'ok'})
    row = _priv.journal_read()[-1]
    assert row['password'] == '***' and 'supersecret123' not in json.dumps(row)


# --- хук failover --------------------------------------------------------------


def test_failover_chain_excludes_cloud_when_privacy_on(iso):
    _priv.set_mode(True)
    r = make_router()
    chain, excluded, _ = r.build_chain({})
    assert chain and all(h['tier'] == 'local' for h in chain)
    assert excluded and all('privacy_mode' in e['reason'] for e in excluded)
    st = r.status()
    assert st['privacy_mode'] is True and st['policy']['privacy_mode'] is True
    ex = r.explain({'q': 'x'})
    assert ex['policy']['privacy_mode'] is True


def test_failover_chain_includes_cloud_when_privacy_off(iso):
    r = make_router()
    chain, excluded, _ = r.build_chain({})
    assert any(h['tier'] != 'local' for h in chain)
    assert r.status()['privacy_mode'] is False


def test_failover_run_never_calls_cloud_hop_when_privacy_on(iso):
    _priv.set_mode(True)
    r = make_router()
    called = []

    def call(hop, task):
        called.append(hop['tier'])
        return 'ok'

    res = r.run({'q': 'hi'}, call=call)
    assert res['success'] is True
    assert called and set(called) == {'local'}


def test_failover_run_blocks_injected_cloud_hop_before_network(iso, monkeypatch):
    _priv.set_mode(True)
    r = make_router()
    cloud_chain = ([{'provider': 'groq', 'model': 'groq-free', 'tier': 'cloud_free'}], [], None)
    monkeypatch.setattr(r, 'build_chain', lambda task=None, include_paid=None, allow_cloud=None: cloud_chain)
    called = []
    res = r.run({'q': 'hi'}, call=lambda hop, task: called.append(hop) or 'ok', correlation_id='c1')
    assert called == []  # ДО сети — ни одного вызова
    assert res['success'] is False
    assert any(a.get('skipped') == 'privacy_blocked' for a in res['attempts'])
    jr = _fo.journal_read()
    assert any(row.get('kind') == 'privacy_blocked' for row in jr)


def test_guarded_base_url_loopback_only_when_privacy_on(iso):
    assert _fo.guarded_base_url('https://api.mistral.ai/v1')[0] is True  # off
    _priv.set_mode(True)
    ok, why = _fo.guarded_base_url('https://api.mistral.ai/v1')
    assert ok is False and 'privacy_mode' in why
    assert _fo.guarded_base_url('http://localhost:11434')[0] is True
    assert _fo.guarded_base_url('http://169.254.169.254/')[0] is False  # SSRF-gate всё ещё работает


# --- хук MCP external ----------------------------------------------------------


def test_mcp_url_non_loopback_rejected_with_privacy_reason_when_on(iso):
    ok, why = validate_mcp_url('http://example.com/sse')
    assert ok is False and 'privacy_mode' not in why  # off — local-first причина
    _priv.set_mode(True)
    ok, why = validate_mcp_url('http://example.com/sse')
    assert ok is False and 'privacy_mode' in why
    assert validate_mcp_url('http://127.0.0.1:9000/sse')[0] is True
    assert validate_mcp_url('http://localhost:9000/sse', allowed_hosts=['localhost'])[0] is True


# --- REST: read-only status + mutating toggle (origin-guard) -------------------


def test_rest_status_read_only(iso, client):
    r = client.get('/api/privacy/status')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['privacy_mode'] is False and data['external_calls'] == 'allowed'
    assert 'redaction' in data and 'scope' in data


def test_rest_mode_requires_origin(iso, client):
    r = client.post('/api/privacy/mode', json={'enabled': True})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'


def test_rest_mode_toggle_flow_and_validation(iso, client):
    r = client.post('/api/privacy/mode', json={'enabled': 'yes'}, headers=GOOD)
    assert r.status_code == 400 and r.json()['code'] == 'bad_enabled'
    r = client.post('/api/privacy/mode', json={'enabled': True, 'note': 'wf'}, headers=GOOD)
    assert r.status_code == 200 and r.json()['success'] is True and r.json()['privacy_mode'] is True
    assert client.get('/api/privacy/status').json()['privacy_mode'] is True
    assert client.get('/api/privacy/status').json()['external_calls'] == 'blocked'
    r = client.post('/api/privacy/mode', json={'enabled': False}, headers=GOOD)
    assert r.status_code == 200 and r.json()['privacy_mode'] is False
    jr = client.get('/api/privacy/journal').json()
    assert jr['success'] is True and len(jr['journal']) >= 2


def test_rest_mode_write_guard_409_on_unknown_schema(iso, client):
    os.makedirs(_priv.DATA_DIR, exist_ok=True)
    with open(_priv.STATE_PATH, 'w', encoding='utf-8') as f:
        json.dump({'owner': 'privacy', 'schema_version': 42, 'data': {}}, f)
    r = client.post('/api/privacy/mode', json={'enabled': True}, headers=GOOD)
    assert r.status_code == 409 and r.json()['code'] == 'write_guard'
