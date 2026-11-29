# -*- coding: utf-8 -*-
"""Lane23 SCREEN-GUARD (issue #148): R-088 / SCR-04 guardrails — core/screen/guardrails.py + REST api/routes_screen_auto.py.

Unit: политика data/screen/guardrails.json (envelope STORAGE_CONTRACT, fail-closed на corrupt/unknown schema),
whitelist/blacklist apps/windows, system-window (UAC/Credential UI) и sensitive (пароли) heuristics,
fail-closed «неизвестное приложение/окно → block», violations в OBS-01 + journal, redact_element (R-089 redaction).
e2e REST (slim-окружение, как tests/test_screen_uia_audit.py): GET /api/screen-auto/guardrails(+violations) read-only,
POST /api/screen-auto/guardrails/check и /policy — без Origin → 403 origin_required, с loopback-Origin → 200/400/409.
"""
import json
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import guards  # noqa: E402
from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core import obs as _obs  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
import core.screen as _screen  # noqa: E402
from core.screen import guardrails as _gr  # noqa: E402
from api import routes_screen_auto as _rsa  # noqa: E402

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
    app = FastAPI(title='drmAIcu screen guardrails e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    _obs.reset()
    monkeypatch.setattr(_screen, 'SCREEN_DIR', str(tmp_path))
    yield tmp_path


# ---------------------------------------------------------------------------
# unit: match / defaults / fail-closed
# ---------------------------------------------------------------------------

def test_match_any_normalized():
    assert _gr.match_any(['chrome'], 'Chrome.exe') == 'chrome'
    assert _gr.match_any(['user account control'], 'User Account Control') == 'user account control'
    assert _gr.match_any(['password'], 'PasswordBox') == 'password'
    assert _gr.match_any(['password'], 'Save button') is None
    assert _gr.match_any([], 'x') is None
    assert _gr.match_any(['x'], '') is None


def test_default_policy_fail_closed_unknown_app_and_window(_isolate):
    v = _gr.check_action('click', {'x': 1, 'y': 2},
                         context={'process': 'chrome.exe', 'title': 'Google Chrome'}, base_dir=str(_isolate))
    assert v['allowed'] is False
    assert 'app_unknown' in v['reasons'] and 'window_unknown' in v['reasons']
    assert v['policy_enabled'] is True


def test_whitelist_allows_listed_app_and_window(_isolate):
    _gr.save_policy({'apps': {'whitelist': ['chrome']}, 'windows': {'whitelist': ['google chrome']}},
                    base_dir=str(_isolate))
    v = _gr.check_action('click', {'x': 1, 'y': 2},
                         context={'process': 'chrome.exe', 'title': 'Google Chrome — профиль'}, base_dir=str(_isolate))
    assert v['allowed'] is True and v['reasons'] == []
    v2 = _gr.check_action('click', {'x': 1, 'y': 2},
                          context={'process': 'notepad.exe', 'title': 'Блокнот'}, base_dir=str(_isolate))
    assert v2['allowed'] is False and 'app_not_whitelisted' in v2['reasons']


def test_unknown_allow_opt_in(_isolate):
    _gr.save_policy({'unknown': 'allow'}, base_dir=str(_isolate))
    v = _gr.check_action('click', {'x': 1, 'y': 2}, context={'process': 'any.exe', 'title': 'Any'},
                         base_dir=str(_isolate))
    assert v['allowed'] is True


def test_blacklist_blocks_even_when_allowed(_isolate):
    _gr.save_policy({'unknown': 'allow', 'apps': {'blacklist': ['evil.exe']},
                     'windows': {'blacklist': [' secretdialog ']}}, base_dir=str(_isolate))
    v = _gr.check_action('click', {'x': 1, 'y': 2}, context={'process': 'evil.exe', 'title': 'Evil'},
                         base_dir=str(_isolate))
    assert v['allowed'] is False and 'app_blacklisted' in v['reasons']
    v = _gr.check_action('click', {'x': 1, 'y': 2}, context={'process': 'ok.exe', 'title': 'SecretDialog'},
                         base_dir=str(_isolate))
    assert v['allowed'] is False and 'window_blacklisted' in v['reasons']


def test_system_window_uac_blocked(_isolate):
    _gr.save_policy({'unknown': 'allow'}, base_dir=str(_isolate))
    v = _gr.check_action('type', {'text': 'yes'},
                         context={'process': 'consent.exe', 'title': 'User Account Control'}, base_dir=str(_isolate))
    assert v['allowed'] is False and 'system_window' in v['reasons']
    v = _gr.check_action('type', {'text': 'yes'},
                         context={'process': 'chrome.exe', 'title': 'Windows Security — вход'}, base_dir=str(_isolate))
    assert v['allowed'] is False and 'system_window' in v['reasons']


def test_sensitive_target_and_element_blocked(_isolate):
    _gr.save_policy({'unknown': 'allow'}, base_dir=str(_isolate))
    v = _gr.check_action('click', {'target': 'PasswordBox'}, context={'process': 'chrome.exe', 'title': 'Вход'},
                         base_dir=str(_isolate))
    assert v['allowed'] is False and 'sensitive_target' in v['reasons']
    v = _gr.check_action('click', {'target': 'loginBtn'},
                         context={'process': 'chrome.exe', 'title': 'Вход',
                                  'element': {'name': 'Пароль', 'automation_id': 'pwdEdit', 'class_name': 'Edit'}},
                         base_dir=str(_isolate))
    assert v['allowed'] is False and 'sensitive_element' in v['reasons']


def test_disabled_policy_allows(_isolate):
    _gr.save_policy({'enabled': False}, base_dir=str(_isolate))
    v = _gr.check_action('click', {'x': 1, 'y': 2}, context={'process': 'consent.exe', 'title': 'User Account Control'},
                         base_dir=str(_isolate))
    assert v['allowed'] is True and v['policy_enabled'] is False


def test_unknown_action_flagged(_isolate):
    _gr.save_policy({'unknown': 'allow'}, base_dir=str(_isolate))
    v = _gr.check_action('fly', {}, context={'process': 'a.exe', 'title': 'A'}, base_dir=str(_isolate))
    assert v['allowed'] is False and 'unknown_action' in v['reasons']


# ---------------------------------------------------------------------------
# unit: policy storage (envelope, fail-closed, locked schema), validate, violations, redaction
# ---------------------------------------------------------------------------

def test_policy_roundtrip_envelope(_isolate):
    merged = _gr.save_policy({'apps': {'whitelist': ['Chrome', 'chrome']}, 'unknown': 'allow'}, base_dir=str(_isolate))
    path = os.path.join(str(_isolate), 'guardrails.json')
    assert os.path.isfile(path)
    with open(path, 'r', encoding='utf-8') as f:
        raw = json.load(f)
    assert raw['owner'] == 'core/screen' and raw['schema_version'] == 1
    assert raw['data']['apps']['whitelist'] == ['Chrome', 'chrome']  # sorted unique
    policy, state, err = _gr.load_policy_state(str(_isolate))
    assert state == 'OK' and err == '' and policy['unknown'] == 'allow'
    assert merged['apps']['whitelist'] == ['Chrome', 'chrome']


def test_corrupt_policy_fail_closed(_isolate):
    path = os.path.join(str(_isolate), 'guardrails.json')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('{broken json')
    policy, state, err = _gr.load_policy_state(str(_isolate))
    assert state == 'CORRUPT' and err
    assert policy['unknown'] == 'block' and policy['enabled'] is True  # fail-closed defaults
    v = _gr.check_action('click', {'x': 1, 'y': 1}, context={'process': 'a.exe', 'title': 'A'}, base_dir=str(_isolate))
    assert v['allowed'] is False


def test_unknown_schema_fail_closed_and_locked(_isolate):
    path = os.path.join(str(_isolate), 'guardrails.json')
    guards.atomic_write_json(path, guards.storage_envelope('core/screen', {'unknown': 'allow'}, 99))
    policy, state, err = _gr.load_policy_state(str(_isolate))
    assert state == 'UNKNOWN_SCHEMA' and 'unknown schema_version' in err
    assert policy['unknown'] == 'block'  # fail-closed
    with pytest.raises(_gr.GuardrailPolicyLocked):
        _gr.save_policy({'unknown': 'allow'}, base_dir=str(_isolate))


def test_validate_policy_errors(_isolate):
    assert _gr.validate_policy('nope') == ['policy must be an object']
    assert any('unknown key' in e for e in _gr.validate_policy({'nope': 1}))
    assert any('unknown' in e for e in _gr.validate_policy({'unknown': 'maybe'}))
    assert any('enabled' in e for e in _gr.validate_policy({'enabled': 'yes'}))
    assert any('whitelist' in e for e in _gr.validate_policy({'apps': {'whitelist': 'chrome'}}))
    assert any('items' in e for e in _gr.validate_policy({'apps': {'whitelist': ['x' * 500]}}))
    assert _gr.validate_policy({'apps': {'whitelist': ['chrome.exe']}, 'unknown': 'block'}) == []
    with pytest.raises(ValueError):
        _gr.save_policy({'unknown': 'maybe'}, base_dir=str(_isolate))


def test_violations_logged_to_obs_and_journal(_isolate):
    _gr.check_action('click', {'x': 1, 'y': 1}, context={'process': 'consent.exe', 'title': 'User Account Control'},
                     base_dir=str(_isolate))
    snap = _obs.snapshot_metrics()
    counters = {k: v for k, v in snap['counters'].items() if k.startswith('screen.guardrails.')}
    assert any(k.startswith('screen.guardrails.violation:') and 'reason=system_window' in k for k in counters)
    assert any(k.startswith('screen.guardrails.check:') and 'result=blocked' in k for k in counters)
    rows = _screen.journal_read(limit=10, base_dir=str(_isolate))
    assert rows and any(r['kind'] == 'guardrails_violation' and r['reason'] == 'system_window' for r in rows)
    summary = _gr.violation_summary()
    assert summary['total'] >= 1 and summary['by_reason'].get('system_window') == 1


def test_redact_element_sensitive_and_sec02(_isolate):
    policy = _gr.load_policy(str(_isolate))
    node = _gr.redact_element({'name': 'Пароль', 'automation_id': 'PasswordBox', 'class_name': 'Edit',
                               'control_type': 50004, 'depth': 2}, policy)
    assert node['sensitive'] is True and node['name'] == '***' and node['automation_id'] == '***'
    node2 = _gr.redact_element({'name': 'Сохранить', 'automation_id': 'saveBtn', 'class_name': 'Button'}, policy)
    assert node2['sensitive'] is False and node2['name'] == 'Сохранить'
    node3 = _gr.redact_element({'name': 'token: abc123xyz', 'class_name': 'Text'}, policy)
    assert 'abc123xyz' not in json.dumps(node3, ensure_ascii=False) and '***' in node3['name']


def test_status_shape(_isolate):
    st = _gr.status(str(_isolate))
    assert st['state'] == 'MISSING' and st['policy_path'] == 'guardrails.json'
    assert set(st['policy']) >= {'enabled', 'unknown', 'apps', 'windows', 'system_windows', 'sensitive', 'redact_values'}
    assert st['violations'] == {'total': 0, 'by_reason': {}}
    assert st['defaults']['system_window_patterns'] and st['defaults']['sensitive_patterns']


# ---------------------------------------------------------------------------
# e2e REST (slim-app)
# ---------------------------------------------------------------------------

def test_guardrails_routes_registered():
    paths = {r.path for r in _rsa.router.routes}
    assert '/api/screen-auto/guardrails' in paths
    assert '/api/screen-auto/guardrails/violations' in paths
    assert '/api/screen-auto/guardrails/check' in paths
    assert '/api/screen-auto/guardrails/policy' in paths


def test_get_guardrails_read_only(client):
    r = client.get('/api/screen-auto/guardrails')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['state'] == 'MISSING'
    assert data['policy']['unknown'] == 'block' and data['policy']['enabled'] is True
    assert data['policy_path'] == 'guardrails.json'
    assert data['violations']['total'] == 0
    assert data['defaults']['sensitive_patterns']


def test_get_violations_read_only(client):
    r = client.get('/api/screen-auto/guardrails/violations?limit=10')
    assert r.status_code == 200 and r.json()['success'] is True
    assert isinstance(r.json()['counters'], dict) and isinstance(r.json()['violations'], list)


def test_check_and_policy_require_origin(client):
    for path, payload in (('/api/screen-auto/guardrails/check', {'action': 'click', 'params': {'x': 1, 'y': 1}}),
                          ('/api/screen-auto/guardrails/policy', {'policy': {'unknown': 'allow'}})):
        r = client.post(path, json=payload)
        assert r.status_code == 403 and r.json()['code'] == 'origin_required', path


def test_check_blocked_by_default_then_allowed_after_policy(client, _isolate):
    payload = {'action': 'click', 'params': {'x': 1, 'y': 2},
               'context': {'process': 'chrome.exe', 'title': 'Google Chrome'}}
    r = client.post('/api/screen-auto/guardrails/check', json=payload, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    verdict = r.json()['verdict']
    assert verdict['allowed'] is False and 'app_unknown' in verdict['reasons']
    assert verdict['correlation_id'] == r.json()['correlation_id']
    r = client.post('/api/screen-auto/guardrails/policy', json={'policy': {'unknown': 'allow'}}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True and r.json()['policy']['unknown'] == 'allow'
    assert os.path.isfile(os.path.join(str(_isolate), 'guardrails.json'))
    r = client.post('/api/screen-auto/guardrails/check', json=payload, headers=GOOD_ORIGIN)
    assert r.json()['verdict']['allowed'] is True
    g = client.get('/api/screen-auto/guardrails').json()
    assert g['state'] == 'OK' and g['violations']['total'] >= 1
    v = client.get('/api/screen-auto/guardrails/violations').json()
    assert any(k.startswith('screen.guardrails.violation:') and 'reason=app_unknown' in k for k in v['counters'])


def test_check_system_window_blocked_and_logged(client):
    r = client.post('/api/screen-auto/guardrails/policy', json={'policy': {'unknown': 'allow'}}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    r = client.post('/api/screen-auto/guardrails/check',
                    json={'action': 'type', 'params': {'text': 'admin'},
                          'context': {'process': 'consent.exe', 'title': 'User Account Control'}},
                    headers=GOOD_ORIGIN)
    verdict = r.json()['verdict']
    assert verdict['allowed'] is False and 'system_window' in verdict['reasons']


def test_policy_invalid_params(client):
    r = client.post('/api/screen-auto/guardrails/policy', json={'policy': 'nope'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'invalid_params'
    r = client.post('/api/screen-auto/guardrails/policy', json={'policy': {'unknown': 'maybe'}}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'invalid_policy' and r.json()['errors']


def test_policy_locked_on_unknown_schema(client, _isolate):
    path = os.path.join(str(_isolate), 'guardrails.json')
    guards.atomic_write_json(path, guards.storage_envelope('core/screen', {'unknown': 'allow'}, 99))
    r = client.post('/api/screen-auto/guardrails/policy', json={'policy': {'unknown': 'allow'}}, headers=GOOD_ORIGIN)
    assert r.status_code == 409 and r.json()['code'] == 'policy_locked'
    g = client.get('/api/screen-auto/guardrails').json()
    assert g['state'] == 'UNKNOWN_SCHEMA'
