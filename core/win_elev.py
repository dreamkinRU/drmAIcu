# -*- coding: utf-8 -*-
"""win32 elevation helpers: is_admin + UAC-релонч лончера (launcher.bat --takeover)."""
import os
import subprocess
import sys


def _decode_console_bytes(raw):
    if isinstance(raw, str):
        return raw
    if not raw:
        return ""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\x00" in raw[:64]:
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8", "cp866", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def is_admin():
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def _run_powershell(script, timeout=30):
    if sys.platform != "win32":
        return None
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, timeout=timeout, creationflags=0x08000000,
        )
    except subprocess.TimeoutExpired:
        return "TIMEOUT"
    except OSError:
        return None
    return proc.stdout or b"", proc.returncode


def elevated_relaunch(base):
    """win32: перезапуск всего лончера (launcher.bat --takeover) через UAC. (ok, code, error).
    Основной путь — PowerShell Start-Process -Verb RunAs (честно сообщает отмену UAC);
    фолбэк — ShellExecuteW 'runas' (SE_ERR_CANCELLED=1223 > 32, проверяется первым)."""
    if sys.platform != "win32":
        return False, "not_windows", "Запуск с правами администратора доступен только на Windows."
    bat = os.path.join(base, "launcher.bat")
    if not os.path.isfile(bat):
        return False, "no_launcher", "Не найден launcher.bat рядом с панелью."
    ps = ("try { Start-Process -FilePath %s -ArgumentList '--takeover' -WorkingDirectory %s -Verb RunAs | Out-Null; Write-Output 'OK' } "
          "catch { Write-Output ('CANCELLED:' + $_.Exception.Message) }") % (ps_quote(bat), ps_quote(base))
    out = _run_powershell(ps, timeout=120)
    if out == "TIMEOUT":
        return False, "uac_timeout", "UAC timeout: \u0434\u0438\u0430\u043b\u043e\u0433 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0438\u044f \u043d\u0435 \u043e\u0442\u0432\u0435\u0447\u0435\u043d \u0437\u0430 120 \u0441 (\u0432\u0442\u043e\u0440\u043e\u0439 \u0437\u0430\u043f\u0443\u0441\u043a \u043d\u0435 \u0432\u044b\u043f\u043e\u043b\u043d\u0435\u043d)."
    if out:
        raw, _code = out
        text = _decode_console_bytes(raw).strip()
        last = text.splitlines()[-1] if text else ""
        if last == "OK":
            return True, None, None
        if last.startswith("CANCELLED"):
            return False, "uac_cancelled", "UAC отклонён: рестарт с правами администратора отменён."
        return False, "shell_failed", last[:300] or text[-300:]
    try:
        import ctypes
        ret = int(ctypes.windll.shell32.ShellExecuteW(None, "runas", bat, "--takeover", base, 1))
    except Exception as e:
        return False, "shell_failed", str(e)
    if ret == 1223:
        return False, "uac_cancelled", "UAC отклонён: рестарт с правами администратора отменён."
    if ret <= 32:
        return False, "shell_failed", "ShellExecuteW код %d" % ret
    return True, None, None
