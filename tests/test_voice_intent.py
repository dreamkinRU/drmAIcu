# -*- coding: utf-8 -*-
"""Lane24 VOICE-INTENT (issue #154, §8.4): R-082 — unit + REST-тесты core/voice/intent.py и
POST /api/voice/intent/parse|run (api/routes_voice.py).

Фейки без engine/моделей: llm (prompt -> JSON-строка), gateway (capability, params, token), caps (список
capabilities Gateway). Проверяем: parse (explicit capability ID / LLM JSON / keyword-rules fallback / fail-closed
unknown + clarify), sanitization entities -> params (whitelist PARAM_KEYS), run через Gateway (READ auto,
WRITE -> confirmation_required + single-use token, unknown capability -> блокировка), OBS-01 voice.intent.*
с correlation_id, journal kind=intent/intent_run, REST: регистрация роутов, origin-guard (403 без Origin),
dry-run parse, mutating run.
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
from core.voice import intent as _intent  # noqa: E402
from core.voice import store as _store  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

CAPS = [
    {'id': 'repos.status', 'permission': 'repos.read', 'level': 'read', 'policy': 'auto'},
    {'id': 'repos.sync', 'permission': 'repos.write', 'level': 'write', 'policy': 'confirm'},
    {'id': 'repos.push', 'permission': 'repos.write', 'level': 'write', 'policy': 'confirm'},
    {'id': 'agent.context.read', 'permission': 'agent.read', 'level': 'read', 'policy': 'auto'},
    {'id': 'screen.uia.action', 'permission': 'screen.write', 'level': 'write', 'policy': 'confirm'},
]


class FakeLLM:
    def __init__(self, answer='{"intent": "unknown", "entities": {}, "confidence": 0.0}', raises=False):
        self.answer = answer
        self.raises = raises
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        if self.raises:
            raise RuntimeError('local model unavailable')
        return self.answer


class FakeGateway:
    def __init__(self):
        self.calls = []

    def __call__(self, capability_id, params, confirmation_token=None):
        self.calls.append({'capability': capability_id, 'params': params, 'token': confirmation_token})
        if capability_id in ('repos.push', 'repos.sync', 'screen.uia.action') and not confirmation_token:
            return {'success': True, 'status': 'confirmation_required', 'capability': capability_id,
                    'permission': 'write', 'confirmation': {'id': 'tok-1', 'ttl_sec': 900}}
        return {'success': True, 'status': 'done', 'capability': capability_id, 'result': {'ok': True}}


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    _obs.reset()
    monkeypatch.setattr(_store, 'VOICE_DIR', str(tmp_path))
    monkeypatch.setattr(_intent, 'resolve_chat_model', lambda allow_cloud=False: None)
    _store.save_config({}, base_dir=str(tmp_path))
    yield tmp_path


def _make_parser(tmp_path, llm=None, gateway=None, caps=None):
    return _intent.IntentParser(llm=llm or FakeLLM(), gateway=gateway or FakeGateway(),
                                caps=(lambda: CAPS) if caps is None else caps,
                                base_dir=str(tmp_path))


# ---------- parse ----------

def test_parse_explicit_capability_id(tmp_path):
    p = _make_parser(tmp_path)
    r = p.parse('выполни repos.status пожалуйста')
    assert r['ok'] is True and r['intent'] == 'capability' and r['capability'] == 'repos.status'
    assert r['parser'] == 'explicit' and r['confidence'] == 1.0
    assert r['requires_confirmation'] is False


def test_parse_llm_json_intent_with_entities(tmp_path):
    llm = FakeLLM('{"intent": "git.push", "entities": {"path": "G:/repo", "junk": "drop"}, "confidence": 0.92}')
    p = _make_parser(tmp_path, llm=llm)
    r = p.parse('запушь изменения в репозиторий')
    assert r['ok'] is True and r['intent'] == 'git.push'
    assert r['capability'] == 'repos.push' and r['level'] == 'write'
    assert r['requires_confirmation'] is True and r['parser'] == 'llm'
    assert r['confidence'] == pytest.approx(0.92)
    assert r['params'] == {'path': 'G:/repo'}
    assert llm.prompts and 'git.push' in llm.prompts[0]


def test_parse_llm_tolerates_prose_around_json(tmp_path):
    llm = FakeLLM('Вот результат:\n{"intent": "git.status", "entities": {}, "confidence": 0.8}\nГотово.')
    p = _make_parser(tmp_path, llm=llm)
    r = p.parse('какой статус у репозитория')
    assert r['ok'] is True and r['intent'] == 'git.status' and r['capability'] == 'repos.status'
    assert r['level'] == 'read' and r['requires_confirmation'] is False


def test_parse_llm_unknown_is_fail_closed(tmp_path):
    llm = FakeLLM('{"intent": "unknown", "entities": {}, "confidence": 0.1}')
    p = _make_parser(tmp_path, llm=llm)
    r = p.parse('абракадабра')
    assert r['ok'] is False and r['intent'] == 'unknown' and r['capability'] is None
    assert r['clarify']


def test_parse_invalid_llm_output_falls_back_to_rules(tmp_path):
    p = _make_parser(tmp_path, llm=FakeLLM('не JSON вообще'))
    r = p.parse('покажи статус репозитория')
    assert r['ok'] is True and r['parser'] == 'rules' and r['intent'] == 'git.status'
    assert r['capability'] == 'repos.status' and r['confidence'] == 0.5


def test_parse_llm_error_rules_fallback_then_unknown(tmp_path):
    p = _make_parser(tmp_path, llm=FakeLLM(raises=True))
    r = p.parse('покажи статус репозитория')
    assert r['parser'] == 'rules' and r['intent'] == 'git.status'
    r2 = p.parse('съешь еще этих мягких французских булок')
    assert r2['ok'] is False and r2['intent'] == 'unknown' and r2['clarify']


def test_parse_empty_text(tmp_path):
    p = _make_parser(tmp_path)
    r = p.parse('   ')
    assert r['ok'] is False and r['code'] == 'empty_text'


def test_parse_entities_sanitized(tmp_path):
    entities = {'path': 'README.md'}
    entities.update({('k%02d' % i): 'x' * 500 for i in range(30)})
    llm = FakeLLM(json.dumps({'intent': 'fs.read', 'entities': entities, 'confidence': 1}))
    p = _make_parser(tmp_path, llm=llm)
    r = p.parse('прочитай файл')
    assert r['intent'] == 'fs.read' and r['capability'] == 'agent.context.read'
    assert len(r['entities']) <= 12
    assert all(len(str(v)) <= 300 for v in r['entities'].values())
    assert r['params'] == {'path': 'README.md'}


def test_parse_logs_obs_and_journal(tmp_path):
    p = _make_parser(tmp_path)
    r = p.parse('выполни repos.status')
    counters = _obs.snapshot_metrics()['counters']
    assert counters.get('voice.intent.parsed') == 1
    assert 'voice.intent.parse_ms.last' in _obs.snapshot_metrics()['gauges']
    events = _obs.query(limit=50, kind='voice.intent')
    assert events and events[0].get('correlation_id') == r['correlation_id']
    fields = events[0].get('fields') or {}
    assert fields.get('intent') == 'capability' and fields.get('capability') == 'repos.status'
    rows = [j for j in _store.journal_read(base_dir=str(tmp_path)) if j.get('kind') == 'intent']
    assert rows and rows[0]['correlation_id'] == r['correlation_id'] and rows[0]['intent'] == 'capability'


def test_parse_unknown_counter(tmp_path):
    p = _make_parser(tmp_path, llm=FakeLLM())
    p.parse('абракадабра')
    assert _obs.snapshot_metrics()['counters'].get('voice.intent.unknown') == 1


# ---------- run ----------

def test_run_read_capability_executes_without_confirmation(tmp_path):
    gw = FakeGateway()
    p = _make_parser(tmp_path, gateway=gw)
    parsed = p.parse('выполни repos.status')
    r = p.run(parsed)
    assert r['success'] is True and r['confirmation_required'] is False
    assert gw.calls and gw.calls[0]['capability'] == 'repos.status' and gw.calls[0]['token'] is None
    assert r['correlation_id'] == parsed['correlation_id']


def test_run_write_capability_requires_confirmation_then_token(tmp_path):
    gw = FakeGateway()
    llm = FakeLLM('{"intent": "git.push", "entities": {}, "confidence": 0.9}')
    p = _make_parser(tmp_path, llm=llm, gateway=gw)
    parsed = p.parse('запушь изменения')
    assert parsed['intent'] == 'git.push' and parsed['requires_confirmation'] is True
    r = p.run(parsed)
    assert r['success'] is True and r['confirmation_required'] is True
    assert r['action']['status'] == 'confirmation_required'
    assert gw.calls[0]['token'] is None
    r2 = p.run(parsed, confirmation_token='tok-1')
    assert r2['success'] is True and r2['confirmation_required'] is False
    assert gw.calls[-1]['token'] == 'tok-1'
    assert _obs.snapshot_metrics()['counters'].get('voice.intent.confirmations') == 1


def test_run_unknown_intent_blocked_no_gateway_call(tmp_path):
    gw = FakeGateway()
    p = _make_parser(tmp_path, llm=FakeLLM(), gateway=gw)
    parsed = p.parse('абракадабра')
    r = p.run(parsed)
    assert r['success'] is False and r['code'] == 'unknown_intent' and r['clarify']
    assert gw.calls == []
    assert _obs.snapshot_metrics()['counters'].get('voice.intent.run_blocked') == 1


def test_run_capability_not_in_registry_blocked(tmp_path):
    gw = FakeGateway()
    p = _make_parser(tmp_path, gateway=gw)
    parsed = {'ok': True, 'intent': 'capability', 'capability': 'evil.delete_all', 'params': {},
              'correlation_id': 'c1'}
    r = p.run(parsed)
    assert r['success'] is False and r['code'] == 'unknown_capability'
    assert gw.calls == []


def test_run_journal_intent_run(tmp_path):
    p = _make_parser(tmp_path)
    parsed = p.parse('выполни repos.status')
    p.run(parsed)
    rows = [j for j in _store.journal_read(base_dir=str(tmp_path)) if j.get('kind') == 'intent_run']
    assert rows and rows[0]['capability'] == 'repos.status' and rows[0]['correlation_id'] == parsed['correlation_id']
    events = _obs.query(limit=50, kind='voice.intent.run')
    assert events and events[0].get('correlation_id') == parsed['correlation_id']
    assert (events[0].get('fields') or {}).get('capability') == 'repos.status'


def test_get_parser_singleton():
    a = _intent.get_parser()
    b = _intent.get_parser()
    assert a is b


# ---------- REST ----------

class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu voice intent e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


@pytest.fixture()
def _fake_parser(tmp_path, monkeypatch):
    llm = FakeLLM('{"intent": "git.status", "entities": {}, "confidence": 0.9}')
    gw = FakeGateway()
    parser = _intent.IntentParser(llm=llm, gateway=gw, caps=lambda: CAPS, base_dir=str(tmp_path))
    monkeypatch.setattr(_intent, 'get_parser', lambda: parser)
    return parser, gw


def test_intent_routes_registered():
    from api.routes_voice import router
    paths = {r.path for r in router.routes}
    assert '/api/voice/intent/parse' in paths
    assert '/api/voice/intent/run' in paths


def test_rest_parse_dry_run(client, _fake_parser):
    r = client.post('/api/voice/intent/parse', json={'text': 'какой статус репозитория'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and 'correlation_id' in data
    parsed = data['parsed']
    assert parsed['ok'] is True and parsed['intent'] == 'git.status' and parsed['capability'] == 'repos.status'
    assert parsed['correlation_id'] == data['correlation_id']


def test_rest_parse_empty_text_400(client, _fake_parser):
    r = client.post('/api/voice/intent/parse', json={'text': '  '}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'empty_text'


def test_rest_parse_requires_origin(client, _fake_parser):
    r = client.post('/api/voice/intent/parse', json={'text': 'статус'})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'


def test_rest_run_requires_origin(client, _fake_parser):
    r = client.post('/api/voice/intent/run', json={'text': 'статус репозитория'})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'


def test_rest_run_read_via_gateway(client, _fake_parser):
    parser, gw = _fake_parser
    r = client.post('/api/voice/intent/run', json={'text': 'статус репозитория'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['capability'] == 'repos.status'
    assert data['confirmation_required'] is False
    assert data['parsed']['intent'] == 'git.status'
    assert gw.calls and gw.calls[0]['capability'] == 'repos.status'


def test_rest_run_write_confirmation(client, _fake_parser, monkeypatch):
    parser, gw = _fake_parser
    monkeypatch.setattr(parser, '_llm', FakeLLM('{"intent": "git.push", "entities": {}, "confidence": 0.9}'))
    r = client.post('/api/voice/intent/run', json={'text': 'запушь'}, headers=GOOD_ORIGIN)
    data = r.json()
    assert data['success'] is True and data['confirmation_required'] is True
    assert data['action']['status'] == 'confirmation_required'
    r2 = client.post('/api/voice/intent/run',
                     json={'parsed': data['parsed'], 'confirmation_token': 'tok-1'}, headers=GOOD_ORIGIN)
    assert r2.json()['success'] is True and r2.json()['confirmation_required'] is False
    assert gw.calls[-1]['token'] == 'tok-1'


def test_rest_run_unknown_intent_fail_closed(client, _fake_parser, monkeypatch):
    parser, gw = _fake_parser
    monkeypatch.setattr(parser, '_llm', FakeLLM('{"intent": "unknown", "entities": {}, "confidence": 0.0}'))
    r = client.post('/api/voice/intent/run', json={'text': 'абракадабра'}, headers=GOOD_ORIGIN)
    data = r.json()
    assert data['success'] is False and data['code'] == 'unknown_intent' and data['clarify']
    assert gw.calls == []
