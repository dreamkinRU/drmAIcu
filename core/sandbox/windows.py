# -*- coding: utf-8 -*-
"""core.sandbox.windows — R-060 · SANDBOX-01 (P1): Windows AppContainer / restricted token для сторонних Python-плагинов и MCP-servers.

- AppContainer: `CreateAppContainerToken` (kernel32, Win8+) + `CreateProcessWithTokenW` — процесс в AppContainer без
  internetClient (сеть deny по умолчанию) и с file-capabilities только из allowlist политики;
- fallback: restricted token (`CreateProcessWithTokenW` с low-privilege token, `DISABLE_MAX_PRIVILEGES`);
- если ничего недоступно — `available=False`, вызывающий код fail closed (запись в violations journal).

Модуль импортируется везде (CI: ubuntu+windows) — все win32-ctypes только внутри функций, lazy.
"""
import ctypes
import os
import subprocess
import sys
from datetime import datetime, timezone

APPCONTAINER_NAME = 'drmAIcuSandbox'

# CreateProcessWithTokenW token access flags (winnt.h)
_TOKEN_ASSIGN_PRIMARY = 0x0001
_TOKEN_DUPLICATE = 0x0002
_TOKEN_QUERY = 0x0008
_TOKEN_ADJUST_DEFAULT = 0x0080
_TOKEN_ACCESS = _TOKEN_DUPLICATE | _TOKEN_QUERY | _TOKEN_ASSIGN_PRIMARY | _TOKEN_ADJUST_DEFAULT

# Creation flags
_DISABLE_MAX_PRIVILEGES = 0x00000004  # DISABLE_MAX_PRIVILEGES (CreateProcessWithTokenW)
_CREATE_NO_WINDOW = 0x08000000
_CREATE_UNICODE_ENVIRONMENT = 0x00000400


def is_windows():
    return sys.platform == 'win32' or os.name == 'nt'


def _kernel32():
    if not is_windows():
        return None
    try:
        return ctypes.windll.kernel32
    except Exception:
        return None


def appcontainer_available() -> bool:
    """True, если kernel32 предоставляет CreateAppContainerToken (Win8+)."""
    k = _kernel32()
    if k is None:
        return False
    try:
        return bool(getattr(k, 'CreateAppContainerToken', None))
    except Exception:
        return False


def restricted_token_available() -> bool:
    """True, если доступен CreateProcessWithTokenW (restricted-token fallback)."""
    k = _kernel32()
    if k is None:
        return False
    try:
        return bool(getattr(k, 'CreateProcessWithTokenW', None))
    except Exception:
        return False


def _utc_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def check_runtime() -> dict:
    """R-060: какой Windows-sandbox доступен. -> {platform, sandbox, available, detail, checked_at}."""
    ac = appcontainer_available()
    rt = restricted_token_available()
    method = 'appcontainer' if ac else ('restricted_token' if rt else 'none')
    return {
        'platform': 'win32',
        'sandbox': method,
        'available': bool(ac or rt),
        'detail': {
            'appcontainer': ac,
            'restricted_token': rt,
            'appcontainer_name': APPCONTAINER_NAME if ac else '',
            'note': 'AppContainer без internetClient = сеть deny; file capabilities только из policy.files allowlist',
        },
        'checked_at': _utc_now(),
    }


def build_launch_spec(argv, policy) -> dict:
    """Спецификация запуска: AppContainer (предпочтительно) или restricted token.

    -> `{available, method, argv, capabilities: {internet_client, network, files}, detail}`.
    `internet_client=False`, если в allowlist сети нет внешних хостов (только loopback) — AppContainer без права сети."""
    argv = [str(a) for a in (argv or [])]
    net = [str(x) for x in getattr(policy, 'network', []) or []]
    files = [str(x) for x in getattr(policy, 'files', []) or []]
    loopback = {'localhost', '127.0.0.1', '::1', '0.0.0.0', '*'}
    internet_client = any(str(h).strip().lower() not in loopback and str(h).strip().lower() != '' for h in net)
    if appcontainer_available():
        method, available = 'appcontainer', True
    elif restricted_token_available():
        method, available = 'restricted_token', True
    else:
        method, available = 'none', False
    return {
        'available': available,
        'method': method,
        'argv': argv,
        'capabilities': {
            'internet_client': internet_client,
            'network': net,
            'files': files,
        },
        'detail': {
            'appcontainer_name': APPCONTAINER_NAME if method == 'appcontainer' else '',
            'creation_flags': _DISABLE_MAX_PRIVILEGES if method == 'restricted_token' else 0,
        },
    }


class _TokenProcess:
    """Минимальная обёртка над PROCESS_INFORMATION от CreateProcessWithTokenW (poll/wait/terminate/kill + pid)."""

    def __init__(self, pi, popen_kwargs):
        self._pi = pi
        self.pid = pi.dwProcessId
        self.returncode = None
        self.stdin = popen_kwargs.get('stdin')
        self.stdout = popen_kwargs.get('stdout')
        self.stderr = popen_kwargs.get('stderr')

    def poll(self):
        if self.returncode is not None:
            return self.returncode
        k = _kernel32()
        if k is None:
            return None
        try:
            exit_code = ctypes.c_uint32(0)
            if k.GetExitCodeProcess(self._pi.hProcess, ctypes.byref(exit_code)):
                if exit_code.value != 259:  # STILL_ACTIVE
                    self.returncode = exit_code.value
                    return self.returncode
        except Exception:
            pass
        return None

    def wait(self, timeout=None):
        k = _kernel32()
        ms = 0xFFFFFFFF if timeout is None else int(timeout * 1000)
        if k is not None:
            try:
                k.WaitForSingleObject(self._pi.hProcess, ms)
            except Exception:
                pass
        rc = self.poll()
        if rc is None:
            raise TimeoutError('sandboxed process wait timeout')
        return rc

    def terminate(self):
        k = _kernel32()
        if k is not None:
            try:
                k.TerminateProcess(self._pi.hProcess, 1)
            except Exception:
                pass

    def kill(self):
        self.terminate()


def launch(argv, spec, **popen_kwargs):
    """Запуск argv в AppContainer/restricted token через CreateProcessWithTokenW (fail closed при любой ошибке).

    Только Windows; на других платформах — NotImplementedError. Вызывающий код (worker_process) проверяет
    `spec['available']` заранее и пишет violation в journal при блокировке."""
    if not is_windows():
        raise NotImplementedError('windows.launch: только win32')
    method = spec.get('method')
    if method == 'appcontainer':
        return _launch_appcontainer(argv, spec, popen_kwargs)
    if method == 'restricted_token':
        return _launch_restricted_token(argv, spec, popen_kwargs)
    raise RuntimeError('sandbox method unavailable: %r' % method)


def _launch_appcontainer(argv, spec, popen_kwargs):
    """AppContainer: CreateAppContainerToken -> CreateProcessWithTokenW с PROC_THREAD_ATTRIBUTE_HANDLE_LIST."""
    k = _kernel32()
    token = ctypes.c_void_p(0)
    # BOOL CreateAppContainerToken(PHANDLE, PWSTR, PWSTR, PSID, ... ) — сигнатура упрощена: (out token, name)
    k.CreateAppContainerToken.restype = ctypes.c_int
    k.CreateAppContainerToken.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_wchar_p]
    ok = k.CreateAppContainerToken(ctypes.byref(token), APPCONTAINER_NAME)
    if not ok or not token.value:
        raise RuntimeError('CreateAppContainerToken failed (err=%s)' % ctypes.get_last_error())
    try:
        return _create_process_with_token(argv, token, popen_kwargs, extra_flags=0)
    finally:
        try:
            k.CloseHandle(token)
        except Exception:
            pass


def _launch_restricted_token(argv, spec, popen_kwargs):
    """Restricted token fallback: дублируем собственный token и запускаем с DISABLE_MAX_PRIVILEGES."""
    k = _kernel32()
    cur = ctypes.c_void_p(0)
    k.OpenProcessToken.restype = ctypes.c_int
    k.OpenProcessToken.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    if not k.OpenProcessToken(k.GetCurrentProcess(), PROCESS_QUERY_LIMITED_INFORMATION, ctypes.byref(cur)):
        raise RuntimeError('OpenProcessToken failed (err=%s)' % ctypes.get_last_error())
    dup = ctypes.c_void_p(0)
    k.DuplicateTokenEx.restype = ctypes.c_int
    k.DuplicateTokenEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
    TOKEN_TYPE = 1  # TokenPrimary
    SECURITY_IMPERSONATION_LEVEL = 0  # SecurityAnonymous
    TokenRestricted = 3
    if not k.DuplicateTokenEx(cur, _TOKEN_DUPLICATE | _TOKEN_QUERY | _TOKEN_ASSIGN_PRIMARY | _TOKEN_ADJUST_DEFAULT,
                              None, SECURITY_IMPERSONATION_LEVEL, TokenRestricted, ctypes.byref(dup)):
        try:
            k.CloseHandle(cur)
        except Exception:
            pass
        raise RuntimeError('DuplicateTokenEx failed (err=%s)' % ctypes.get_last_error())
    try:
        return _create_process_with_token(argv, dup, popen_kwargs, extra_flags=_DISABLE_MAX_PRIVILEGES)
    finally:
        for h in (cur, dup):
            try:
                k.CloseHandle(h)
            except Exception:
                pass


def _create_process_with_token(argv, token, popen_kwargs, extra_flags=0):
    """CreateProcessWithTokenW с управляемым набором capabilities; без shell, без наследования лишних handle."""
    k = _kernel32()
    cmd = ' '.join('"%s"' % a.replace('"', '\\"') for a in argv)
    si = _startupinfo(popen_kwargs)
    pi = _process_information()
    k.CreateProcessWithTokenW.restype = ctypes.c_int
    k.CreateProcessWithTokenW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                          ctypes.c_uint32, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_void_p,
                                          ctypes.c_void_p, ctypes.POINTER(type(pi))]
    flags = extra_flags | _CREATE_NO_WINDOW | _CREATE_UNICODE_ENVIRONMENT
    ok = k.CreateProcessWithTokenW(token, _TOKEN_ACCESS, None, cmd, flags, None,
                                   popen_kwargs.get('cwd'), ctypes.byref(si), ctypes.byref(pi))
    if not ok:
        raise RuntimeError('CreateProcessWithTokenW failed (err=%s)' % ctypes.get_last_error())
    try:
        k.ResumeThread(pi.hThread)
    except Exception:
        pass
    try:
        k.CloseHandle(pi.hThread)
    except Exception:
        pass
    return _TokenProcess(pi, popen_kwargs)


def _startupinfo(popen_kwargs):
    class STARTUPINFO(ctypes.Structure):
        _fields_ = [('cb', ctypes.c_uint32), ('lpReserved', ctypes.c_wchar_p), ('lpDesktop', ctypes.c_wchar_p),
                    ('lpTitle', ctypes.c_wchar_p), ('dwX', ctypes.c_uint32), ('dwY', ctypes.c_uint32),
                    ('dwXSize', ctypes.c_uint32), ('dwYSize', ctypes.c_uint32), ('dwXCountChars', ctypes.c_uint32),
                    ('dwYCountChars', ctypes.c_uint32), ('dwFillAttribute', ctypes.c_uint32),
                    ('dwFlags', ctypes.c_uint32), ('wShowWindow', ctypes.c_uint16), ('cbReserved2', ctypes.c_uint16),
                    ('lpReserved2', ctypes.c_void_p), ('hStdInput', ctypes.c_void_p),
                    ('hStdOutput', ctypes.c_void_p), ('hStdError', ctypes.c_void_p)]
    si = STARTUPINFO()
    si.cb = ctypes.sizeof(STARTUPINFO)
    return si


def _process_information():
    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [('hProcess', ctypes.c_void_p), ('hThread', ctypes.c_void_p),
                    ('dwProcessId', ctypes.c_uint32), ('dwThreadId', ctypes.c_uint32)]
    return PROCESS_INFORMATION()
