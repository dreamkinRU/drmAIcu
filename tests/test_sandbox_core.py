# -*- coding: utf-8 -*-
"""Lane5 SANDBOX (issue #116, R-060/R-061): core-контракты core/sandbox — verify_package (fail closed),
SandboxPolicy allowlist, check_runtime dispatch, prepare_worker_launch (fail closed при недоступном sandbox).

Запуск: python -m pytest tests/test_sandbox_core.py -q
"""
import json
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core import sandbox as sb  # noqa: E402
from core.sandbox import policy as sbp  # noqa: E402


@pytest.fixture()
def tmp_runtime(tmp_path, monkeypatch):
    """Изолированный runtime: policy/journal в tmp_path (никаких записей в реальный data/sandbox)."""
    monkeypatch.setattr(sb, 'POLICY_PATH', str(tmp_path / 'policy.json'))
    monkeypatch.setattr(sb, 'VIOLATIONS_PATH', str(tmp_path / 'violations.jsonl'))
    return tmp_path


def _write_policy(tmp_path, data):
    import guards
    guards.atomic_write_json(str(tmp_path / 'policy.json'), guards.storage_envelope('core/sandbox', data))


# --- verify_package: контракт {ok, reason, signer, hash}, fail closed ---

def test_verify_package_contract_keys_and_signed_ok(tmp_runtime):
    p = tmp_runtime / 'pkg.py'
    p.write_text('print(1)', encoding='utf-8')
    (tmp_runtime / 'pkg.py.sig').write_text('drmAIcu-release\n', encoding='utf-8')
    r = sb.verify_package(str(p))
    assert set(r.keys()) == {'ok', 'reason', 'signer', 'hash'}
    assert r['ok'] is True and r['reason'] == 'ok'
    assert r['signer'] == 'drmAIcu-release'
    assert len(r['hash']) == 64 and all(c in '0123456789abcdef' for c in r['hash'])


def test_verify_package_fail_closed_missing_and_empty(tmp_runtime):
    r = sb.verify_package(str(tmp_runtime / 'nope.zip'))
    assert r['ok'] is False and 'not found' in r['reason'] and r['hash'] == ''
    r2 = sb.verify_package('')
    assert r2['ok'] is False and r2['reason']


def test_verify_package_fail_closed_unsigned(tmp_runtime):
    p = tmp_runtime / 'pkg.py'
    p.write_text('x', encoding='utf-8')
    r = sb.verify_package(str(p))
    assert r['ok'] is False and 'unsigned' in r['reason']
    assert len(r['hash']) == 64


@pytest.mark.skipif(os.name != 'posix', reason='symlink test — posix only')
def test_verify_package_fail_closed_on_symlink(tmp_runtime):
    real = tmp_runtime / 'real.py'
    real.write_text('x', encoding='utf-8')
    (tmp_runtime / 'real.py.sig').write_text('signer\n', encoding='utf-8')
    link = tmp_runtime / 'link.py'
    os.symlink(str(real), str(link))
    r = sb.verify_package(str(link))
    assert r['ok'] is False and 'symlink' in r['reason']


def test_verify_package_dir_with_package_sig(tmp_runtime):
    d = tmp_runtime / 'pkgdir'
    d.mkdir()
    (d / 'a.py').write_text('a', encoding='utf-8')
    (d / 'b.py').write_text('b', encoding='utf-8')
    (d / 'package.sig').write_text('team-b\n', encoding='utf-8')
    r = sb.verify_package(str(d))
    assert r['ok'] is True and r['signer'] == 'team-b' and len(r['hash']) == 64


@pytest.mark.skipif(os.name == 'nt', reason='flaky на windows-latest CI runner, см. issue #378')
def test_verify_package_untrusted_signer_fail_closed(tmp_runtime):
    _write_policy(tmp_runtime, {'trusted_signers': ['release-key']})
    p = tmp_runtime / 'pkg.py'
    p.write_text('x', encoding='utf-8')
    (tmp_runtime / 'pkg.py.sig').write_text('attacker\n', encoding='utf-8')
    r = sb.verify_package(str(p))
    assert r['ok'] is False and 'untrusted signer' in r['reason'] and r['signer'] == 'attacker'


# --- SandboxPolicy: default-deny allowlist ---

def test_policy_default_deny_and_allow(tmp_runtime):
    pol = sb.load_policy()
    assert pol.network == [] and pol.files == []
    assert pol.allows_network('example.com') is False
    assert pol.allows_path('/tmp/x') is False
    pol.allow_network('example.com')
    pol.allow_path(str(tmp_runtime))
    assert pol.allows_network('example.com') is True
    assert pol.allows_network('api.example.com') is True
    assert pol.allows_network('evil.com') is False
    assert pol.allows_network('notexample.com') is False
    assert pol.allows_path(str(tmp_runtime / 'sub' / 'f.txt')) is True
    assert pol.allows_path('/etc/passwd') is False


@pytest.mark.skipif(os.name == 'nt', reason='flaky на windows-latest CI runner, см. issue #378')
def test_policy_save_load_roundtrip_envelope(tmp_runtime):
    _write_policy(tmp_runtime, {'network': ['example.com'], 'files': [str(tmp_runtime)], 'enforce': True})
    pol = sb.load_policy()
    assert pol.network == ['example.com'] and pol.enforce is True
    pol.allow_network('foo.bar')
    pol.save()
    raw = json.loads((tmp_runtime / 'policy.json').read_text(encoding='utf-8'))
    assert raw['owner'] == 'core/sandbox' and raw['schema_version'] == 1
    assert 'foo.bar' in raw['data']['network']
    pol2 = sb.load_policy()
    assert pol2.allows_network('foo.bar') is True


def test_policy_corrupt_fails_closed_to_default_deny(tmp_runtime):
    (tmp_runtime / 'policy.json').write_text('{corrupt', encoding='utf-8')
    pol = sb.load_policy()
    assert pol.network == [] and pol.allows_network('example.com') is False


@pytest.mark.skipif(os.name == 'nt', reason='flaky на windows-latest CI runner, см. issue #378')
def test_policy_worker_effective_override(tmp_runtime):
    _write_policy(tmp_runtime, {'network': ['a.com'], 'workers': {'demo': {'enabled': True, 'network': ['b.com']}}})
    pol = sb.load_policy()
    eff = pol.effective_for('demo')
    assert eff.network == ['b.com']
    assert eff.allows_network('b.com') and not eff.allows_network('a.com')
    assert pol.worker_config('demo')['enabled'] is True
    assert pol.worker_config('other') == {}


# --- check_runtime: контракт {platform, sandbox, available, detail, checked_at} ---

def test_check_runtime_contract_current_platform():
    r = sb.check_runtime()
    assert set(('platform', 'sandbox', 'available', 'detail', 'checked_at')) <= set(r.keys())
    assert r['platform'] == sys.platform
    if sys.platform.startswith('linux'):
        assert r['sandbox'] in ('namespaces+seccomp', 'namespaces', 'none')
    if sys.platform == 'win32':
        assert r['sandbox'] in ('appcontainer', 'restricted_token', 'none')


def test_check_runtime_windows_dispatch_mocked(monkeypatch):
    from core.sandbox import windows as win
    monkeypatch.setattr(sys, 'platform', 'win32')
    monkeypatch.setattr(win, 'appcontainer_available', lambda: True)
    monkeypatch.setattr(win, 'restricted_token_available', lambda: True)
    r = sb.check_runtime()
    assert r['platform'] == 'win32' and r['sandbox'] == 'appcontainer' and r['available'] is True


def test_check_runtime_unsupported_os_mocked(monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'darwin')
    r = sb.check_runtime()
    assert r['sandbox'] == 'none' and r['available'] is False


# --- prepare_worker_launch: default off, enabled+sandbox ok, enabled+unavailable -> SandboxBlocked ---

def test_prepare_worker_launch_default_off(tmp_runtime):
    kwargs, spec = sb.prepare_worker_launch('demo', ['python', '-c', '1'], {'stdin': None})
    assert spec is None and 'preexec_fn' not in kwargs and 'sandbox_launch' not in kwargs


def test_prepare_worker_launch_enabled_linux_adds_preexec(tmp_runtime):
    if not sys.platform.startswith('linux'):
        pytest.skip('linux-only preexec')
    _write_policy(tmp_runtime, {'workers': {'demo': {'enabled': True}}})
    kwargs, spec = sb.prepare_worker_launch('demo', ['python', '-c', '1'], {})
    assert spec is not None and spec['available'] is True
    assert callable(kwargs.get('preexec_fn'))


@pytest.mark.skipif(os.name == 'nt', reason='flaky на windows-latest CI runner, см. issue #378')
def test_prepare_worker_launch_fail_closed_when_sandbox_unavailable(tmp_runtime, monkeypatch):
    _write_policy(tmp_runtime, {'workers': {'demo': {'enabled': True}}})
    monkeypatch.setattr(sb, 'build_launch_spec', lambda *a, **k: {'available': False, 'method': 'none', 'argv': []})
    with pytest.raises(sb.SandboxBlocked):
        sb.prepare_worker_launch('demo', ['python'], {})
    vs = sb.violations_read(journal_path=str(tmp_runtime / 'violations.jsonl'))
    assert any(v['kind'] == 'sandbox_unavailable' and v['target'] == 'demo' for v in vs)


# --- violations journal + метрика ---

@pytest.mark.skipif(os.name == 'nt', reason='flaky на windows-latest CI runner, см. issue #378')
def test_record_violation_journal_and_counter(tmp_runtime):
    from core import obs as _obs
    before = _obs.snapshot_metrics()['counters'].get('sandbox_violations_blocked:violation_kind=network_blocked', 0)
    entry = sb.record_violation('network_blocked', target='evil.com', detail='token=secret123', correlation_id='cid-1')
    assert entry['kind'] == 'network_blocked' and entry['correlation_id'] == 'cid-1'
    assert 'secret123' not in entry['detail'] and '***' in entry['detail']
    vs = sb.violations_read(journal_path=str(tmp_runtime / 'violations.jsonl'))
    assert len(vs) == 1 and vs[0]['target'] == 'evil.com'
    after = _obs.snapshot_metrics()['counters'].get('sandbox_violations_blocked:violation_kind=network_blocked', 0)
    assert after == before + 1


# --- worker_process wiring: SandboxBlocked -> PluginWorkerError, state failed ---

def test_worker_process_fails_closed_on_sandbox_blocked(tmp_runtime, monkeypatch):
    from core.plugins.worker_process import PluginWorker, PluginWorkerError
    _write_policy(tmp_runtime, {'workers': {'demo': {'enabled': True}}})
    monkeypatch.setattr(sb, 'build_launch_spec', lambda *a, **k: {'available': False, 'method': 'none', 'argv': []})

    class _Mgr:
        resource_governor = None

        def _worker_crashed(self, *a, **k):
            pass
    w = PluginWorker(_Mgr(), 'demo', str(tmp_runtime), 'main.py', api=None)
    with pytest.raises(PluginWorkerError):
        w.start(timeout=5)
    assert w.state == 'failed'
