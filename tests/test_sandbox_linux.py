# -*- coding: utf-8 -*-
"""Lane5 SANDBOX R-061 (issue #116): Linux namespaces + seccomp — моки + платформенный смоук (skip если unshare запрещён).

BPF-фильтр проверяем структурно (sock_filter инструкции), preexec — с подменённым os.unshare/_apply_seccomp,
реальный запуск процесса в namespaces+seccomp — только если unshare(CLONE_NEWUSER) доступен в окружении.

Запуск: python -m pytest tests/test_sandbox_linux.py -q
"""
import os
import struct
import subprocess
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core.sandbox import linux as lx  # noqa: E402
from core.sandbox import policy as sbp  # noqa: E402

pytestmark = pytest.mark.skipif(not sys.platform.startswith('linux'), reason='linux-only')


def _policy(net=None, files=None):
    return sbp.SandboxPolicy({'network': net or [], 'files': files or []})


# --- seccomp BPF ---

def test_seccomp_filter_structure():
    blob = lx.build_seccomp_filter()
    n, pad = struct.unpack('<HH', blob[:4])
    nrs = lx.denied_syscall_numbers()
    assert n == 1 + len(nrs) + 2 and pad == 0
    body = blob[4:]
    assert len(body) == n * 8
    first = struct.unpack('<HBBI', body[:8])
    assert first[0] == (lx.BPF_LD | lx.BPF_W | lx.BPF_ABS) and first[3] == 0
    allow = struct.unpack('<HBBI', body[(1 + len(nrs)) * 8:(2 + len(nrs)) * 8])
    assert allow[0] == (lx.BPF_RET | lx.BPF_K) and allow[3] == lx.SECCOMP_RET_ALLOW
    kill = struct.unpack('<HBBI', body[(2 + len(nrs)) * 8:(3 + len(nrs)) * 8])
    assert kill[0] == (lx.BPF_RET | lx.BPF_K) and kill[3] == lx.SECCOMP_RET_KILL_PROCESS
    denied_set = {struct.unpack('<HBBI', body[(i + 1) * 8:(i + 2) * 8])[3] for i in range(len(nrs))}
    assert denied_set == set(nrs)
    for i in range(len(nrs)):
        code, jt, jf, k = struct.unpack('<HBBI', body[(i + 1) * 8:(i + 2) * 8])
        assert code == (lx.BPF_JMP | lx.BPF_JEQ | lx.BPF_K) and jf == 0
        assert (i + 1) + 1 + jt == 2 + len(nrs), 'JEQ match должен попадать на RET KILL'


def test_denied_syscall_numbers_known_arch():
    nrs = lx.denied_syscall_numbers()
    assert nrs, 'empty denylist'
    if lx._arch() == 'x86_64':
        assert 165 in nrs and 101 in nrs  # mount, ptrace


def test_build_seccomp_filter_unknown_arch_raises(monkeypatch):
    monkeypatch.setattr(lx, '_arch', lambda: 'mips-weird')
    with pytest.raises(ValueError):
        lx.build_seccomp_filter()


# --- namespaces / preexec (моки) ---

def test_network_denied_flag():
    assert lx.network_denied(_policy(net=[])) is True
    assert lx.network_denied(_policy(net=['localhost'])) is True
    assert lx.network_denied(_policy(net=['api.example.com'])) is False


def test_build_launch_spec_namespaces_and_net_ns():
    spec = lx.build_launch_spec(['python', '-c', '1'], _policy())
    assert spec['available'] is True
    assert spec['method'] in ('namespaces+seccomp', 'namespaces')
    assert 'net' in spec['namespaces'] and 'user' in spec['namespaces'] and 'mount' in spec['namespaces']
    assert spec['capabilities']['network_denied'] is True
    spec2 = lx.build_launch_spec(['python'], _policy(net=['example.com']))
    assert 'net' not in spec2['namespaces'] and spec2['capabilities']['network_denied'] is False


def test_make_preexec_calls_unshare_and_seccomp(monkeypatch):
    calls = {}
    monkeypatch.setattr(os, 'unshare', lambda flags: calls.setdefault('flags', flags))
    monkeypatch.setattr(lx, '_apply_seccomp', lambda denylist=None: calls.setdefault('seccomp', True))
    fn = lx.make_preexec(_policy())
    fn()
    flags = calls['flags']
    assert flags & lx.CLONE_NEWUSER and flags & lx.CLONE_NEWNS and flags & lx.CLONE_NEWNET
    assert calls['seccomp'] is True
    fn2 = lx.make_preexec(_policy(net=['example.com']))
    calls.clear()
    fn2()
    assert not (calls['flags'] & lx.CLONE_NEWNET)


def test_apply_to_popen_adds_preexec_fn():
    kwargs = lx.apply_to_popen({'stdin': None}, _policy())
    assert callable(kwargs['preexec_fn']) and kwargs['stdin'] is None


def test_check_runtime_linux_contract():
    r = lx.check_runtime()
    assert r['platform'] == 'linux'
    assert r['sandbox'] in ('namespaces+seccomp', 'namespaces', 'none')
    assert set(('namespaces', 'seccomp', 'arch', 'denylist', 'unshare_cli')) <= set(r['detail'].keys())
    assert r['available'] == bool(r['detail']['namespaces'])


# --- платформенный смоук: реальный запуск в namespaces+seccomp (skip если unshare запрещён CI) ---

def _unshare_probe():
    try:
        proc = subprocess.run([sys.executable, '-c', 'import os; os.unshare(0x10000000)'], capture_output=True, timeout=15)
        return proc.returncode == 0
    except Exception:
        return False


@pytest.mark.skipif(not _unshare_probe(), reason='user namespaces недоступны в этом окружении')
def test_smoke_real_sandboxed_process_runs():
    code = 'import os,sys; sys.stdout.write("pid=%d\\n" % os.getpid())'
    proc = subprocess.run([sys.executable, '-c', code], capture_output=True, timeout=30,
                          preexec_fn=lx.make_preexec(_policy()), text=True)
    assert proc.returncode == 0 and proc.stdout.startswith('pid=')


@pytest.mark.skipif(not _unshare_probe(), reason='user namespaces недоступны в этом окружении')
def test_smoke_seccomp_kills_denied_syscall():
    import ctypes
    code = (
        'import ctypes; libc=ctypes.CDLL(None); '
        'libc.ptrace(0,0,0,0); '
        'import sys; sys.stdout.write("alive")'
    )
    proc = subprocess.run([sys.executable, '-c', code], capture_output=True, timeout=30,
                          preexec_fn=lx.make_preexec(_policy()), text=True)
    assert proc.returncode != 0 and 'alive' not in proc.stdout
