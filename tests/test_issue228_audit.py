# -*- coding: utf-8 -*-
"""issue #228 (\u00a712.4 п.3\u20135) \u2014 audit-верификация принятых решений (только tests/, без UI/version bump).

п.3: Capability Gateway (R-018) + confirmation tokens (R-146):
  - CRITICAL без token \u2192 confirmation_required, handler НЕ вызван (fail-closed);
  - WRITE без token \u2192 confirmation_required;
  - token с неверным params-hash \u2192 confirmation_invalid;
  - token single-use: после успешного consume повтор отклоняется.
п.4: wakeword строго opt-in (enabled=False по умолчанию) и available=False без пакета/модели.
п.5: coding agent \u2014 self-check fail-closed; vibe-loop при self_check=fail НЕ применяет patch.
"""
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import agent_engine as AE
from core.plugins.permissions import permission_level
from core.voice import wakeword as _ww
from core.voice import vad as _vad
from core.vibe import selfcheck as _sc


def _gw_with_caps():
    gw = AE.CapabilityGateway(engine=None)
    calls = []

    def handler(params):
        calls.append(params)
        return {'ok': True}

    gw.register(AE.AgentCapability('test.write_thing', 'test.write', handler,
                                   schema={'type': 'object', 'properties': {}}))
    gw.register(AE.AgentCapability('test.delete_thing', 'test.delete', handler,
                                   schema={'type': 'object', 'properties': {}}))
    return gw, calls


def test_p3_critical_requires_token_and_handler_not_called_without_it():
    assert permission_level('test.delete') == 'critical'
    gw, calls = _gw_with_caps()
    r = gw.execute('test.delete_thing', params={})
    assert r['success'] is True and r['status'] == 'confirmation_required'
    assert r['permission'] == 'critical'
    assert calls == []


def test_p3_write_requires_token_and_handler_not_called_without_it():
    assert permission_level('test.write') == 'write'
    gw, calls = _gw_with_caps()
    r = gw.execute('test.write_thing', params={})
    assert r['success'] is True and r['status'] == 'confirmation_required'
    assert r['permission'] == 'write'
    assert calls == []


def test_p3_token_params_mismatch_rejected_fail_closed():
    gw, calls = _gw_with_caps()
    r = gw.execute('test.delete_thing', params={'a': 1})
    cid = r['confirmation']['id']
    bad = gw.execute('test.delete_thing', params={'a': 2}, confirmation_token=cid)
    assert bad['success'] is False and bad['code'] == 'confirmation_invalid'
    assert calls == []


def test_p3_token_single_use_after_success():
    gw, calls = _gw_with_caps()
    r = gw.execute('test.delete_thing', params={'a': 1})
    cid = r['confirmation']['id']
    ok = gw.execute('test.delete_thing', params={'a': 1}, confirmation_token=cid)
    assert ok['success'] is True and len(calls) == 1
    again = gw.execute('test.delete_thing', params={'a': 1}, confirmation_token=cid)
    assert again['success'] is False and again['code'] == 'confirmation_invalid'
    assert len(calls) == 1


def test_p4_wakeword_opt_in_default_and_unavailable_without_package(tmp_path, monkeypatch):
    monkeypatch.setattr(_vad, 'wakeword_available',
                        lambda: {'available': False, 'detail': 'openwakeword missing'})
    eng = _ww.WakeWordEngine(base_dir=str(tmp_path))
    st = eng.status()
    assert st['enabled'] is False
    assert st['available'] is False
    assert st['reason'] != 'ok'
    assert eng.feed(b'\x00\x00' * 160) == []


def test_p4_wakeword_unavailable_without_model_file(tmp_path, monkeypatch):
    monkeypatch.setattr(_vad, 'wakeword_available', lambda: {'available': True, 'detail': 'ok'})
    eng = _ww.WakeWordEngine(base_dir=str(tmp_path))
    st = eng.status()
    assert st['available'] is False
    assert 'не скачана' in st['reason']


def test_p5_selfcheck_fail_closed_on_empty_patch(tmp_path):
    sc = _sc.SelfCheck(base_dir=str(tmp_path))
    r = sc.run({'patch_id': 'x', 'operations': []})
    assert r['success'] is False and r['verdict'] == 'fail'


def test_p5_vibe_loop_selfcheck_fail_blocks_apply(tmp_path):
    from core.vibe import loop as _loop

    patch = {'patch_id': 'vibe-t', 'operations': [
        {'target_file': 'tools/notes.txt', 'type': 'full_replace', 'full_file_content': 'hello'}]}
    applied = []

    def _llm(prompt, model=None, provider=None):
        return json.dumps(patch)

    loop = _loop.VibeLoop(
        llm=_llm,
        router=lambda t: {'model': 'm', 'provider': 'ollama', 'reason': 't'},
        skills=None,
        gateway=lambda cid, params, token=None: {'success': True, 'status': 'done'},
        preview=lambda p: {'success': True, 'operations': p.get('operations', [])},
        apply=lambda p: applied.append(p.get('patch_id')) or {'success': True},
        self_check=lambda p: {'success': False, 'verdict': 'fail', 'reasons': ['boom']},
        base_dir=str(tmp_path),
    )
    res = loop.run('test task', mode='single', apply=True, max_iterations=1)
    run = res['run']
    assert run['status'] in ('failed', 'escalated')
    assert any(a.get('signal') == 'self_check_failed' for a in run.get('attempts') or [])
    assert run['patch'] is None
    assert applied == []
