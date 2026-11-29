# -*- coding: utf-8 -*-
"""core.sandbox.linux — R-061 · SANDBOX-02 (P2): Linux namespaces + seccomp для сторонних Python-плагинов и MCP-servers.

- namespaces: `os.unshare(CLONE_NEWUSER|CLONE_NEWNS|CLONE_NEWPID|CLONE_NEWUTS|CLONE_NEWIPC (+CLONE_NEWNET, если сеть deny))`
  в `preexec_fn` — отдельные user/mount/pid/uts/ipc namespaces; сеть — отдельный net-ns, когда allowlist пуст;
- seccomp: BPF-фильтр через `prctl(PR_SET_NO_NEW_PRIVS)` + `prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER)` — default ALLOW,
  KILL_PROCESS для denylist системных вызовов (mount, ptrace, module-load, kexec, bpf, unshare/setns и т.п.);
- file allowlist контролируется политикой (`SandboxPolicy.allows_path`) — check до запуска + API `/api/sandbox/check`.

Модуль импортируется везде (CI: ubuntu+windows) — все Linux-специфичные вызовы lazy/проверяются в check_runtime().
"""
import ctypes
import os
import platform
import shutil
import struct
import sys
from datetime import datetime, timezone

# --- seccomp BPF constants ---
PR_SET_NO_NEW_PRIVS = 38
PR_SET_SECCOMP = 22
SECCOMP_MODE_FILTER = 2
SECCOMP_RET_KILL_PROCESS = 0x80000000
SECCOMP_RET_ALLOW = 0x7FFF0000
BPF_LD = 0x00
BPF_W = 0x00
BPF_ABS = 0x20
BPF_JMP = 0x05
BPF_JEQ = 0x10
BPF_K = 0x00
BPF_RET = 0x06

# denylist syscalls (поведение default-ALLOW, блокируем опасные); номера — per-arch ниже
DENYLIST_SYSCALLS = (
    'mount', 'umount2', 'pivot_root', 'ptrace', 'kexec_load', 'kexec_file_load',
    'init_module', 'finit_module', 'delete_module', 'reboot', 'swapon', 'swapoff',
    'iopl', 'ioperm', 'bpf', 'perf_event_open', 'open_by_handle_at', 'name_to_handle_at',
    'unshare', 'setns',
)

_SYSCALL_NR = {
    'x86_64': {
        'mount': 165, 'umount2': 166, 'pivot_root': 155, 'ptrace': 101, 'kexec_load': 246,
        'kexec_file_load': 320, 'init_module': 175, 'finit_module': 313, 'delete_module': 176,
        'reboot': 169, 'swapon': 167, 'swapoff': 168, 'iopl': 172, 'ioperm': 173,
        'bpf': 321, 'perf_event_open': 298, 'open_by_handle_at': 304, 'name_to_handle_at': 303,
        'unshare': 272, 'setns': 308, 'clone3': 435,
    },
    'aarch64': {
        'mount': 40, 'umount2': 39, 'pivot_root': 41, 'ptrace': 117, 'kexec_load': 104,
        'kexec_file_load': 401, 'init_module': 105, 'finit_module': 382, 'delete_module': 106,
        'reboot': 142, 'swapon': 424, 'swapoff': 425, 'iopl': 0, 'ioperm': 0,
        'bpf': 280, 'perf_event_open': 241, 'open_by_handle_at': 36, 'name_to_handle_at': 37,
        'unshare': 272, 'setns': 268, 'clone3': 435,
    },
}

# CLONE_NEW* flags
CLONE_NEWNS = 0x00020000
CLONE_NEWUTS = 0x04000000
CLONE_NEWIPC = 0x08000000
CLONE_NEWPID = 0x20000000
CLONE_NEWUSER = 0x10000000
CLONE_NEWNET = 0x40000000

_LOOPBACK = {'localhost', '127.0.0.1', '::1', '0.0.0.0', '*'}


def is_linux():
    return sys.platform.startswith('linux')


def unshare_available() -> bool:
    """CLI `unshare` или `os.unshare` (py3.12+)."""
    if hasattr(os, 'unshare'):
        return True
    return shutil.which('unshare') is not None


def seccomp_supported() -> bool:
    """libc prctl доступен (Linux)."""
    if not is_linux():
        return False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return hasattr(libc, 'prctl')
    except Exception:
        return False


def namespaces_supported() -> bool:
    return is_linux() and unshare_available()


def _arch():
    return platform.machine().lower()


def denied_syscall_numbers(denylist=None) -> list:
    table = _SYSCALL_NR.get(_arch(), {})
    out = []
    for name in (denylist or DENYLIST_SYSCALLS):
        nr = table.get(name)
        if nr:
            out.append(nr)
    return sorted(set(out))


def build_seccomp_filter(denylist=None) -> bytes:
    """BPF sock_fprog: default ALLOW, для syscall из denylist — SECCOMP_RET_KILL_PROCESS.

    -> bytes (struct sock_fprog: u16 len + pad + ptr на массив sock_filter)."""
    nrs = denied_syscall_numbers(denylist)
    if not nrs:
        raise ValueError('no denylist syscall numbers for arch %r' % _arch())

    class SockFilter(ctypes.Structure):
        _fields_ = [('code', ctypes.c_uint16), ('jt', ctypes.c_uint8), ('jf', ctypes.c_uint8), ('k', ctypes.c_uint32)]

    prog = []
    prog.append(SockFilter(BPF_LD | BPF_W | BPF_ABS, 0, 0, 0))  # load syscall nr (offset 0 в struct seccomp_data)
    # [LD] [JEQ nr_i -> KILL]... [RET ALLOW] [RET KILL]: non-match падает на следующий JEQ, после последнего — на ALLOW
    kill_pos = 1 + len(nrs) + 1
    for i, nr in enumerate(nrs):
        jt = kill_pos - (i + 1) - 1
        prog.append(SockFilter(BPF_JMP | BPF_JEQ | BPF_K, jt, 0, nr))
    prog.append(SockFilter(BPF_RET | BPF_K, 0, 0, SECCOMP_RET_ALLOW))
    prog.append(SockFilter(BPF_RET | BPF_K, 0, 0, SECCOMP_RET_KILL_PROCESS))
    arr = (SockFilter * len(prog))(*prog)
    blob = bytes(arr)
    return struct.pack('<HH', len(prog), 0) + blob


def _prctl(option, arg2=0, arg3=0, arg4=0, arg5=0):
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.restype = ctypes.c_int
    libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    rc = libc.prctl(option, arg2, arg3, arg4, arg5)
    if rc != 0:
        err = ctypes.get_errno()
        raise OSError(err, 'prctl(%d) failed: errno=%d' % (option, err))
    return rc


def _apply_seccomp(denylist=None):
    """В процессе-потомке: PR_SET_NO_NEW_PRIVS + SECCOMP_MODE_FILTER. Fail closed (raise при неудаче)."""
    blob = build_seccomp_filter(denylist)
    n = struct.unpack('<H', blob[:2])[0]
    filters = (ctypes.c_uint8 * len(blob[4:])).from_buffer_copy(blob[4:])

    class SockFprog(ctypes.Structure):
        _fields_ = [('len', ctypes.c_uint16), ('pad', ctypes.c_uint16), ('filter', ctypes.POINTER(ctypes.c_uint8))]
    fp = SockFprog(len=n, pad=0, filter=ctypes.cast(filters, ctypes.POINTER(ctypes.c_uint8)))
    _prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)
    _prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.addressof(fp), 0, 0)


def network_denied(policy) -> bool:
    """True, если allowlist сети не даёт внешнего доступа (только loopback/пусто) → отдельный CLONE_NEWNET."""
    net = [str(h).strip().lower() for h in getattr(policy, 'network', []) or []]
    return not any(h and h not in _LOOPBACK for h in net)


def make_preexec(policy, denylist=None):
    """preexec_fn для subprocess: unshare(namespaces) + seccomp denylist. Fail closed — исключение в потомке убьёт exec."""
    flags = CLONE_NEWUSER | CLONE_NEWNS | CLONE_NEWPID | CLONE_NEWUTS | CLONE_NEWIPC
    if network_denied(policy):
        flags |= CLONE_NEWNET

    def _preexec():
        os.unshare(flags)
        try:
            with open('/proc/self/setgroups', 'w') as f:
                f.write('deny')
        except OSError:
            pass
        uid = os.getuid()
        gid = os.getgid()
        try:
            with open('/proc/self/uid_map', 'w') as f:
                f.write('0 %d 1' % uid)
            with open('/proc/self/gid_map', 'w') as f:
                f.write('0 %d 1' % gid)
        except OSError:
            pass
        _apply_seccomp(denylist)

    return _preexec


def apply_to_popen(kwargs, policy, denylist=None):
    """Добавить preexec_fn в kwargs Popen (Linux)."""
    kwargs = dict(kwargs)
    kwargs['preexec_fn'] = make_preexec(policy, denylist)
    return kwargs


def build_launch_spec(argv, policy) -> dict:
    """Спецификация запуска: namespaces + seccomp через preexec_fn.

    -> `{available, method: 'namespaces+seccomp'|'namespaces'|'none', argv, namespaces, seccomp, capabilities, detail}`."""
    argv = [str(a) for a in (argv or [])]
    ns = namespaces_supported()
    sc = seccomp_supported()
    net = [str(x) for x in getattr(policy, 'network', []) or []]
    files = [str(x) for x in getattr(policy, 'files', []) or []]
    namespaces = ['user', 'mount', 'pid', 'uts', 'ipc'] + ([] if network_denied(policy) else [])
    if network_denied(policy):
        namespaces.append('net')
    if ns and sc:
        method, available = 'namespaces+seccomp', True
    elif ns:
        method, available = 'namespaces', True
    else:
        method, available = 'none', False
    return {
        'available': available,
        'method': method,
        'argv': argv,
        'namespaces': namespaces,
        'seccomp': sc,
        'capabilities': {'network': net, 'files': files, 'network_denied': network_denied(policy)},
        'detail': {'unshare_cli': shutil.which('unshare') or '', 'arch': _arch(),
                   'denylist': list(DENYLIST_SYSCALLS)},
    }


def _utc_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def check_runtime() -> dict:
    """R-061: какой Linux-sandbox доступен. -> {platform, sandbox, available, detail, checked_at}."""
    ns = namespaces_supported()
    sc = seccomp_supported()
    method = 'namespaces+seccomp' if (ns and sc) else ('namespaces' if ns else 'none')
    return {
        'platform': 'linux',
        'sandbox': method,
        'available': bool(ns),
        'detail': {
            'namespaces': ns,
            'unshare_cli': shutil.which('unshare') or '',
            'os_unshare': hasattr(os, 'unshare'),
            'seccomp': sc,
            'arch': _arch(),
            'denylist': list(DENYLIST_SYSCALLS),
            'note': 'preexec_fn: unshare(user,mount,pid,uts,ipc[,net]) + prctl no_new_privs + seccomp BPF (denylist KILL)',
        },
        'checked_at': _utc_now(),
    }
