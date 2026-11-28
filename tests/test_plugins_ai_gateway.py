# -*- coding: utf-8 -*-
"""AI-01 (R-018): Capability Gateway AI-агента — capability ID, schema-validated params,
READ auto / WRITE-CRITICAL confirm, single-use token TTL 15 мин; делегирование plugin-capabilities."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_engine as AE  # module-object: атрибуты читаются из текущих globals (api/shared.get_engine() делает importlib.reload)

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _gw(**kw):
    kw.setdefault('plugin_manager', lambda: None)
    return AE.CapabilityGateway(**kw)


def test_gateway_ttl_is_15_minutes():
    assert AE.GATEWAY_TTL_SECONDS == 900


def test_builtin_capabilities_listed_with_schema_and_auto_policy():
    gw = _gw()
    caps = {c['id']: c for c in gw.list_capabilities()}
    for cid in ('agent.context.read', 'providers.status', 'models.list'):
        assert cid in caps, cid
        assert caps[cid]['permission'].endswith('.read')
        assert caps[cid]['policy'] == 'auto'
        assert caps[cid]['schema'] is not None
        assert caps[cid]['source'] == 'agent'


def test_validate_params_schema_errors():
    schema = {'type': 'object', 'required': ['files'],
              'properties': {'files': {'type': 'array', 'minItems': 1, 'maxItems': 10, 'items': {'type': 'string'}}}}
    assert AE.validate_params(schema, {}) == ['missing required param: files']
    assert AE.validate_params(schema, {'files': 'x'}) == ["param 'files' must be of type array"]
    assert AE.validate_params(schema, {'files': []}) == ["param 'files' must have at least 1 items"]
    assert AE.validate_params(schema, {'files': [1]}) == ["param 'files'[0] must be of type string"]
    assert AE.validate_params(schema, {'files': ['README.md']}) == []
    assert AE.validate_params(None, {'anything': 1}) == []
    assert AE.validate_params(schema, [1, 2]) == ['params must be an object']


def test_execute_invalid_and_unknown_capability_id():
    gw = _gw()
    r = gw.execute('NOT A CAP')
    assert r['success'] is False and r['code'] == 'invalid_capability_id'
    r = gw.execute('nope.nope')
    assert r['success'] is False and r['code'] == 'unknown_capability'


def test_read_capability_auto_without_token():
    gw = _gw()
    r = gw.execute('agent.context.read', params={'files': ['README.md']})
    assert r['success'] is True and r['status'] == 'done'
    assert r['result']['files'][0]['path'] == 'README.md'
    assert 'drmAIcu' in r['result']['files'][0]['content']
    r = gw.execute('agent.context.read', params={'files': ['../outside.txt']})
    assert r['success'] is True
    assert 'outside project root' in r['result']['files'][0]['error']


def test_read_capability_rejects_token_and_bad_params():
    gw = _gw()
    r = gw.execute('agent.context.read', params={'files': ['README.md']}, confirmation_token='x')
    assert r['success'] is False and r['code'] == 'unexpected_confirmation'
    r = gw.execute('agent.context.read', params={'files': [123]})
    assert r['success'] is False and r['code'] == 'invalid_params'
    assert any('files' in e for e in r['errors'])
    r = gw.execute('models.list', params={'provider': 'evil'})
    assert r['success'] is False and r['code'] == 'invalid_params'


def _register_write_cap(gw, calls):
    gw.register(AE.AgentCapability('agent.test.write', 'agent.test.write', lambda p: calls.append(p) or {'ok': True},
                                schema={'type': 'object', 'required': ['item'],
                                        'properties': {'item': {'type': 'string'}}},
                                description='test write'))


def test_write_capability_requires_confirmation_then_single_use_token():
    t = [1000.0]
    gw = _gw(now=lambda: t[0])
    calls = []
    _register_write_cap(gw, calls)

    r = gw.execute('agent.test.write', params={'item': 'x'})
    assert r['success'] is True and r['status'] == 'confirmation_required'
    assert r['permission'] == 'write'
    cid = r['confirmation']['id']
    assert r['confirmation']['expires_in'] == 900
    assert any(c['id'] == cid for c in gw.pending_confirmations())

    r = gw.execute('agent.test.write', params={'item': 'y'}, confirmation_token=cid)
    assert r['success'] is False and r['code'] == 'confirmation_invalid'

    r = gw.execute('agent.test.write', params={'item': 'x'}, confirmation_token=cid)
    assert r['success'] is True and r['status'] == 'done' and r['result'] == {'ok': True}
    assert calls == [{'item': 'x'}]

    r = gw.execute('agent.test.write', params={'item': 'x'}, confirmation_token=cid)
    assert r['success'] is False and r['code'] == 'confirmation_invalid'

    r2 = gw.execute('agent.test.write', params={'item': 'z'})
    cid2 = r2['confirmation']['id']
    t[0] += 901
    r = gw.execute('agent.test.write', params={'item': 'z'}, confirmation_token=cid2)
    assert r['success'] is False and r['code'] == 'confirmation_invalid'


def test_decide_approve_executes_reject_drops():
    gw = _gw()
    calls = []
    _register_write_cap(gw, calls)
    cid = gw.execute('agent.test.write', params={'item': 'a'})['confirmation']['id']
    r = gw.decide(cid, approve=True)
    assert r['success'] is True and r['status'] == 'done'
    assert calls == [{'item': 'a'}]

    cid = gw.execute('agent.test.write', params={'item': 'b'})['confirmation']['id']
    r = gw.decide(cid, approve=False)
    assert r['success'] is True and r['status'] == 'rejected'
    assert gw.pending_confirmations() == []
    r = gw.decide(cid, approve=False)
    assert r['success'] is False and r['code'] == 'confirmation_invalid'


class _FakeRec:
    def __init__(self, pid):
        self.id = pid
        self.status = 'running'


class _FakeRegistry:
    def __init__(self, ids):
        self._ids = ids

    def all(self):
        return [_FakeRec(i) for i in self._ids]

    def get(self, pid):
        return _FakeRec(pid) if pid in self._ids else None


class _FakePluginManager:
    def __init__(self):
        self.registry = _FakeRegistry(['demo'])
        self.exec_calls = []

    def info(self, pid):
        return {'capabilities': [{'name': 'read_store', 'permission': 'demo.storage.read', 'policy': 'auto', 'description': 'd'},
                                 {'name': 'write_store', 'permission': 'demo.storage.write', 'policy': 'confirm', 'description': 'w'}]}

    def exec(self, pid, capability, params=None, confirmation_token=None):
        self.exec_calls.append((pid, capability, params, confirmation_token))
        if capability == 'write_store' and not confirmation_token:
            return {'status': 'confirmation_required',
                    'confirmation': {'id': 'tok1', 'capability': capability, 'params': params}}
        return {'status': 'done', 'result': {'ran': capability}}


def test_plugin_capability_delegation_and_listing():
    mgr = _FakePluginManager()
    gw = AE.CapabilityGateway(plugin_manager=lambda: mgr)
    caps = {c['id']: c for c in gw.list_capabilities()}
    assert caps['demo.read_store']['source'] == 'plugin:demo'
    assert caps['demo.write_store']['policy'] == 'confirm'

    r = gw.execute('demo.read_store', params={})
    assert r['success'] is True and r['status'] == 'done' and r['source'] == 'plugin:demo'

    r = gw.execute('demo.write_store', params={'item': 'x'})
    assert r['success'] is True and r['status'] == 'confirmation_required'
    assert r['confirmation']['id'] == 'tok1'

    r = gw.execute('demo.write_store', params={'item': 'x'}, confirmation_token='tok1')
    assert r['status'] == 'done'
    assert mgr.exec_calls[-1][3] == 'tok1'

    r = gw.execute('unknown_plug.cap')
    assert r['success'] is False and r['code'] == 'unknown_capability'


def test_gateway_error_from_handler_maps_to_code():
    gw = _gw()

    def boom(params):
        raise AE.GatewayError('url_rejected', 'bad url')

    gw.register(AE.AgentCapability('agent.test.boom', 'agent.test.read', boom, schema=None))
    r = gw.execute('agent.test.boom', params={})
    assert r['success'] is False and r['code'] == 'url_rejected'


def test_engine_wires_gateway():
    e = AE.AgentEngine({'ollama_url': 'http://127.0.0.1:11434'}, log_callback=lambda m, l: None)
    assert isinstance(e.gateway, AE.CapabilityGateway)
    ids = [c['id'] for c in e.list_capabilities()]
    assert 'agent.context.read' in ids
    r = e.execute_capability('agent.context.read', params={'files': ['README.md']})
    assert r['success'] is True
