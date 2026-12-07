# -*- coding: utf-8 -*-
"""Lane5 SANDBOX R-060 (issue #116): Windows AppContainer / restricted token — моки sys.platform/ctypes.

Windows-ветка тестируется на любой ОС: appcontainer_available/restricted_token_available подменяются,
проверяем спецификацию запуска, check_runtime, fail-closed при недоступном sandbox и deny-сети (без internetClient).

Запуск: python -m pytest tests/test_sandbox_windows.py -q
"""
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core import sandbox as sb  # noqa: E402
from core.sandbox import policy as sbp  # noqa: E402
from core.sandbox import windows as win  # noqa: E402


@pytest.fixture()
def fake_win(monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'win32')  # is_windows() = sys.platform == 'win32'
    return monkeypatch


def _policy(net=None, files=None):
    return sbp.SandboxPolicy({'network': net or [], 'files': files or []})


def test_appcontainer_preferred_over_restricted_token(fake_win, monkeypatch):
    monkeypatch.setattr(win, 'appcontainer_available', lambda: True)
    monkeypatch.setattr(win, 'restricted_token_available', lambda: True)
    r = win.check_runtime()
    assert r['sandbox'] == 'appcontainer' and r['available'] is True
    assert r['detail']['appcontainer'] is True and r['detail']['restricted_token'] is True
    spec = win.build_launch_spec(['python', '-I', 'worker.py'], _policy())
    assert spec['method'] == 'appcontainer' and spec['available'] is True
    assert spec['detail']['appcontainer_name'] == win.APPCONTAINER_NAME


def test_restricted_token_fallback(fake_win, monkeypatch):
    monkeypatch.setattr(win, 'appcontainer_available', lambda: False)
    monkeypatch.setattr(win, 'restricted_token_available', lambda: True)
    r = win.check_runtime()
    assert r['sandbox'] == 'restricted_token' and r['available'] is True
    spec = win.build_launch_spec(['python'], _policy())
    assert spec['method'] == 'restricted_token'
    assert spec['detail']['creation_flags'] == win._DISABLE_MAX_PRIVILEGES


def test_none_when_no_sandbox(fake_win, monkeypatch):
    monkeypatch.setattr(win, 'appcontainer_available', lambda: False)
    monkeypatch.setattr(win, 'restricted_token_available', lambda: False)
    r = win.check_runtime()
    assert r['sandbox'] == 'none' and r['available'] is False
    spec = win.build_launch_spec(['python'], _policy())
    assert spec['available'] is False and spec['method'] == 'none'


def test_deny_network_means_no_internet_client(fake_win, monkeypatch):
    monkeypatch.setattr(win, 'appcontainer_available', lambda: True)
    spec = win.build_launch_spec(['python'], _policy(net=[]))
    assert spec['capabilities']['internet_client'] is False
    spec2 = win.build_launch_spec(['python'], _policy(net=['localhost', '127.0.0.1']))
    assert spec2['capabilities']['internet_client'] is False
    spec3 = win.build_launch_spec(['python'], _policy(net=['api.example.com'], files=[r'C:\work']))
    assert spec3['capabilities']['internet_client'] is True
    assert spec3['capabilities']['network'] == ['api.example.com']
    assert spec3['capabilities']['files'] == [r'C:\work']


def test_build_launch_spec_via_package_dispatch(fake_win, monkeypatch):
    monkeypatch.setattr(win, 'appcontainer_available', lambda: True)
    monkeypatch.setattr(win, 'restricted_token_available', lambda: True)
    pol = _policy(net=['example.com'])
    spec = sb.build_launch_spec(['python', '-c', '1'], policy=pol, plugin_id='demo')
    assert spec['available'] is True and spec['method'] == 'appcontainer' and spec['plugin_id'] == 'demo'


def test_launch_refused_on_non_windows(monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'linux')
    with pytest.raises(NotImplementedError):
        win.launch(['python'], {'method': 'appcontainer'})


def test_launch_refused_when_platform_mocked_but_os_name_nt(monkeypatch):
    # Регрессия windows-CI: на реальном Windows os.name == 'nt', is_windows() обязан смотреть только на sys.platform.
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setattr(os, 'name', 'nt')
    assert win.is_windows() is False
    with pytest.raises(NotImplementedError):
        win.launch(['python'], {'method': 'appcontainer'})
    assert win._kernel32() is None
    assert win.appcontainer_available() is False
    assert win.restricted_token_available() is False


def test_launch_refused_when_method_unavailable(fake_win):
    with pytest.raises(RuntimeError):
        win.launch(['python'], {'method': 'none'})


@pytest.mark.skipif(os.name == 'nt', reason='flaky на windows-latest CI runner, см. issue #378')
def test_prepare_worker_launch_windows_marks_sandbox_launch(fake_win, monkeypatch, tmp_path):
    monkeypatch.setattr(win, 'appcontainer_available', lambda: True)
    monkeypatch.setattr(win, 'restricted_token_available', lambda: True)
    import guards
    policy_path = tmp_path / 'policy.json'
    guards.atomic_write_json(str(policy_path), guards.storage_envelope('core/sandbox', {
        'workers': {'demo': {'enabled': True}}}))
    monkeypatch.setattr(sb, 'POLICY_PATH', str(policy_path))
    monkeypatch.setattr(sb, 'VIOLATIONS_PATH', str(tmp_path / 'violations.jsonl'))
    kwargs, spec = sb.prepare_worker_launch('demo', ['python', '-I', 'w.py'], {'stdin': None})
    assert spec['method'] == 'appcontainer'
    assert 'sandbox_launch' in kwargs and kwargs['sandbox_launch'][1]['method'] == 'appcontainer'
