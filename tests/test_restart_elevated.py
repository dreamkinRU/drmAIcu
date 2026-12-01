import importlib
import json
import os

rs = importlib.import_module("api.routes_system")
sup = importlib.import_module("launcher_supervisor")


def _fake_threading(monkeypatch):
    class FakeThread:
        def __init__(self, target=None, daemon=None):
            self.target = target

        def start(self):
            pass
    monkeypatch.setattr(rs.threading, "Thread", FakeThread)


def test_is_admin_non_windows(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "linux")
    assert rs._is_admin() is False


def test_elevated_relaunch_non_windows(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "linux")
    ok, code, _err = rs._elevated_relaunch()
    assert ok is False and code == "not_windows"


def test_s_elevation_non_windows(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "linux")
    data = json.loads(rs.s_elevation().body)
    assert data["success"] is True and data["supported"] is False and data["admin"] is False


def test_restart_elevated_writes_elevated_flag(monkeypatch, tmp_path):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    monkeypatch.setattr(rs, "_is_admin", lambda: False)
    monkeypatch.setattr(rs, "_elevated_relaunch", lambda: (True, None, None))
    monkeypatch.setattr(rs, "ELEVATED_RESTART_FLAG", str(tmp_path / "restart-elevated.flag"))
    monkeypatch.setattr(rs, "RESTART_FLAG", str(tmp_path / "restart.flag"))
    _fake_threading(monkeypatch)
    data = json.loads(rs.s_restart().body)
    assert data["success"] is True and data["elevated"] is True
    assert os.path.exists(str(tmp_path / "restart-elevated.flag"))
    assert not os.path.exists(str(tmp_path / "restart.flag"))


def test_restart_elevated_uac_cancelled(monkeypatch, tmp_path):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    monkeypatch.setattr(rs, "_is_admin", lambda: False)
    monkeypatch.setattr(rs, "_elevated_relaunch", lambda: (False, "uac_cancelled", "отмена"))
    monkeypatch.setattr(rs, "ELEVATED_RESTART_FLAG", str(tmp_path / "restart-elevated.flag"))
    monkeypatch.setattr(rs, "RESTART_FLAG", str(tmp_path / "restart.flag"))
    _fake_threading(monkeypatch)
    resp = rs.s_restart()
    assert resp.status_code == 409
    assert json.loads(resp.body)["code"] == "uac_cancelled"
    assert not os.path.exists(str(tmp_path / "restart-elevated.flag"))
    assert not os.path.exists(str(tmp_path / "restart.flag"))


def test_restart_plain_when_already_admin(monkeypatch, tmp_path):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    monkeypatch.setattr(rs, "_is_admin", lambda: True)
    monkeypatch.setattr(rs, "ELEVATED_RESTART_FLAG", str(tmp_path / "restart-elevated.flag"))
    monkeypatch.setattr(rs, "RESTART_FLAG", str(tmp_path / "restart.flag"))
    _fake_threading(monkeypatch)
    data = json.loads(rs.s_restart().body)
    assert data["success"] is True and data["elevated"] is False
    assert os.path.exists(str(tmp_path / "restart.flag"))
    assert not os.path.exists(str(tmp_path / "restart-elevated.flag"))


def test_restart_plain_non_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(rs.sys, "platform", "linux")
    monkeypatch.setattr(rs, "ELEVATED_RESTART_FLAG", str(tmp_path / "restart-elevated.flag"))
    monkeypatch.setattr(rs, "RESTART_FLAG", str(tmp_path / "restart.flag"))
    _fake_threading(monkeypatch)
    data = json.loads(rs.s_restart().body)
    assert data["elevated"] is False
    assert os.path.exists(str(tmp_path / "restart.flag"))


def test_supervisor_flags_pending(monkeypatch, tmp_path):
    f1 = tmp_path / "restart.flag"
    f2 = tmp_path / "restart-elevated.flag"
    monkeypatch.setattr(sup, "FLAG", f1)
    monkeypatch.setattr(sup, "ELEVATED_FLAG", f2)
    assert sup.flags_pending() is False
    f2.write_text("elevated")
    assert sup.flags_pending() is True


def test_supervisor_and_bat_sources():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "launcher_supervisor.py"), encoding="utf-8") as fh:
        src = fh.read()
    assert "--takeover" in src and "ELEVATED_FLAG" in src and "restart-elevated.flag" in src
    assert "flags_pending()" in src
    with open(os.path.join(root, "launcher.bat"), encoding="utf-8") as fh:
        bat = fh.read()
    assert "launcher_supervisor.py %*" in bat


def _win32_with_bat(monkeypatch, tmp_path):
    import sys as _sys
    monkeypatch.setattr(rs.sys, "platform", "win32")
    monkeypatch.setattr(rs, "BASE", str(tmp_path))
    (tmp_path / "launcher.bat").write_text("@echo off\n")
    return _sys


def test_elevated_relaunch_ps_ok(monkeypatch, tmp_path):
    _win32_with_bat(monkeypatch, tmp_path)
    calls = []
    def fake_ps(script, timeout=30):
        calls.append(script)
        return ("OK", 0)
    monkeypatch.setattr(rs, "_run_powershell", fake_ps)
    ok, code, _err = rs._elevated_relaunch()
    assert ok is True and code is None
    assert "Start-Process" in calls[0] and "-Verb RunAs" in calls[0] and "--takeover" in calls[0]


def test_elevated_relaunch_ps_cancelled(monkeypatch, tmp_path):
    _win32_with_bat(monkeypatch, tmp_path)
    monkeypatch.setattr(rs, "_run_powershell", lambda script, timeout=30: ("CANCELLED:The operation was canceled by the user", 0))
    ok, code, err = rs._elevated_relaunch()
    assert ok is False and code == "uac_cancelled" and "UAC" in err


def test_elevated_relaunch_ps_error(monkeypatch, tmp_path):
    _win32_with_bat(monkeypatch, tmp_path)
    monkeypatch.setattr(rs, "_run_powershell", lambda script, timeout=30: ("some powershell error", 1))
    ok, code, _err = rs._elevated_relaunch()
    assert ok is False and code == "shell_failed"


def test_elevated_relaunch_fallback_shellexecute(monkeypatch, tmp_path):
    _sys = _win32_with_bat(monkeypatch, tmp_path)
    monkeypatch.setattr(rs, "_run_powershell", lambda script, timeout=30: None)

    class FakeShell32:
        ret = 42
        def ShellExecuteW(self, *a):
            return self.ret
    class FakeWindll:
        shell32 = FakeShell32()
    class FakeCtypes:
        windll = FakeWindll()
    monkeypatch.setitem(_sys.modules, "ctypes", FakeCtypes)
    ok, _code, _err = rs._elevated_relaunch()
    assert ok is True
    FakeShell32.ret = 1223
    ok, code, _err = rs._elevated_relaunch()
    assert ok is False and code == "uac_cancelled"
    FakeShell32.ret = 5
    ok, code, _err = rs._elevated_relaunch()
    assert ok is False and code == "shell_failed"


def test_elevated_relaunch_no_launcher(monkeypatch, tmp_path):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    monkeypatch.setattr(rs, "BASE", str(tmp_path))
    ok, code, _err = rs._elevated_relaunch()
    assert ok is False and code == "no_launcher"


def test_ps_quote():
    assert rs._ps_quote("C:\\a'b") == "'C:\\a''b'"
