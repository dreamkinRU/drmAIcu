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
    assert "TAKEOVER_LOCK" in src and "takeover.lock" in src and "except OSError" in src
    assert "def _start_children_with_retry" in src and "STARTUP_ATTEMPTS" in src
    assert "not first and ELEVATED_FLAG.exists()" in src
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
    monkeypatch.setattr(rs._win_elev, "_run_powershell", fake_ps)
    ok, code, _err = rs._elevated_relaunch()
    assert ok is True and code is None
    assert "Start-Process" in calls[0] and "-Verb RunAs" in calls[0] and "--takeover" in calls[0]


def test_elevated_relaunch_ps_cancelled(monkeypatch, tmp_path):
    _win32_with_bat(monkeypatch, tmp_path)
    monkeypatch.setattr(rs._win_elev, "_run_powershell", lambda script, timeout=30: ("CANCELLED:The operation was canceled by the user", 0))
    ok, code, err = rs._elevated_relaunch()
    assert ok is False and code == "uac_cancelled" and "UAC" in err


def test_elevated_relaunch_ps_error(monkeypatch, tmp_path):
    _win32_with_bat(monkeypatch, tmp_path)
    monkeypatch.setattr(rs._win_elev, "_run_powershell", lambda script, timeout=30: ("some powershell error", 1))
    ok, code, _err = rs._elevated_relaunch()
    assert ok is False and code == "shell_failed"


def test_elevated_relaunch_fallback_shellexecute(monkeypatch, tmp_path):
    _sys = _win32_with_bat(monkeypatch, tmp_path)
    monkeypatch.setattr(rs._win_elev, "_run_powershell", lambda script, timeout=30: None)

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


mgr = importlib.import_module("core.updater.manager")
we = importlib.import_module("core.win_elev")


def _journal_ok(monkeypatch):
    monkeypatch.setattr(mgr, "_load_journal", lambda: {"schema": 1, "state": "RESTART_REQUIRED", "id": "a" * 32})


def test_request_restart_elevated_when_not_admin(monkeypatch, tmp_path):
    _journal_ok(monkeypatch)
    monkeypatch.setattr(mgr, "BASE", str(tmp_path))
    monkeypatch.setattr(mgr.sys, "platform", "win32")
    monkeypatch.setattr(we, "is_admin", lambda: False)
    calls = []
    monkeypatch.setattr(we, "elevated_relaunch", lambda base: calls.append(base) or (True, None, None))
    res = mgr.manager.request_restart("a" * 32)
    assert res["success"] is True and res["elevated"] is True
    assert (tmp_path / "restart-elevated.flag").exists()
    assert not (tmp_path / "restart.flag").exists()
    assert calls == [str(tmp_path)]


def test_request_restart_uac_cancelled_keeps_panel(monkeypatch, tmp_path):
    _journal_ok(monkeypatch)
    monkeypatch.setattr(mgr, "BASE", str(tmp_path))
    monkeypatch.setattr(mgr.sys, "platform", "win32")
    monkeypatch.setattr(we, "is_admin", lambda: False)
    monkeypatch.setattr(we, "elevated_relaunch", lambda base: (False, "uac_cancelled", "отмена"))
    import pytest
    with pytest.raises(mgr.UpdateError) as exc:
        mgr.manager.request_restart("a" * 32)
    assert exc.value.code == "uac_cancelled"
    assert not (tmp_path / "restart-elevated.flag").exists()
    assert not (tmp_path / "restart.flag").exists()


def test_request_restart_plain_when_admin(monkeypatch, tmp_path):
    _journal_ok(monkeypatch)
    monkeypatch.setattr(mgr, "BASE", str(tmp_path))
    monkeypatch.setattr(mgr.sys, "platform", "win32")
    monkeypatch.setattr(we, "is_admin", lambda: True)
    res = mgr.manager.request_restart("a" * 32)
    assert res["success"] is True and "elevated" not in res
    assert (tmp_path / "restart.flag").exists()


def test_win_elev_ps_quote_and_non_windows():
    assert we.ps_quote("C:" + chr(92) + "a'b") == "'C:" + chr(92) + "a''b'"
    import sys as _sys
    old = _sys.platform
    try:
        _sys.platform = "linux"
        assert we.is_admin() is False
        ok, code, _ = we.elevated_relaunch("/nonexistent")
        assert ok is False and code == "not_windows"
    finally:
        _sys.platform = old


def test_elevated_relaunch_ps_timeout_no_fallback(monkeypatch, tmp_path):
    _win32_with_bat(monkeypatch, tmp_path)
    monkeypatch.setattr(rs._win_elev, "_run_powershell", lambda script, timeout=30: "TIMEOUT")
    ok, code, err = rs._elevated_relaunch()
    assert ok is False and code == "uac_timeout" and "120" in err


def test_request_restart_elevated_idempotent_when_flag_exists(monkeypatch, tmp_path):
    _journal_ok(monkeypatch)
    monkeypatch.setattr(mgr, "BASE", str(tmp_path))
    monkeypatch.setattr(mgr.sys, "platform", "win32")
    monkeypatch.setattr(we, "is_admin", lambda: False)
    (tmp_path / "restart-elevated.flag").write_text("x")

    def _boom(base):
        raise AssertionError("elevated_relaunch must not run twice")
    monkeypatch.setattr(we, "elevated_relaunch", _boom)
    res = mgr.manager.request_restart("a" * 32)
    assert res["success"] is True and res["elevated"] is True


def test_restart_elevated_flag_exists_no_relaunch(monkeypatch, tmp_path):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    monkeypatch.setattr(rs, "_is_admin", lambda: False)

    def _boom():
        raise AssertionError("relaunch twice")
    monkeypatch.setattr(rs, "_elevated_relaunch", _boom)
    monkeypatch.setattr(rs, "ELEVATED_RESTART_FLAG", str(tmp_path / "restart-elevated.flag"))
    monkeypatch.setattr(rs, "RESTART_FLAG", str(tmp_path / "restart.flag"))
    (tmp_path / "restart-elevated.flag").write_text("elevated")
    _fake_threading(monkeypatch)
    data = json.loads(rs.s_restart().body)
    assert data["success"] is True and data["elevated"] is True
    assert not os.path.exists(str(tmp_path / "restart.flag"))


def test_supervisor_stop_tolerates_dead_child():
    class Dead:
        def poll(self):
            return 0

        def terminate(self):
            raise ProcessLookupError()

        def wait(self, timeout=None):
            return 0

        def kill(self):
            raise ProcessLookupError()
    sup.stop([Dead()])


def test_takeover_lock_excl_and_stale(monkeypatch, tmp_path):
    monkeypatch.setattr(sup, "TAKEOVER_LOCK", tmp_path / "takeover.lock")
    assert sup._acquire_takeover_lock() is True
    assert sup._acquire_takeover_lock() is False
    (tmp_path / "takeover.lock").write_text("999999999")
    assert sup._acquire_takeover_lock() is True
    sup._release_takeover_lock()
    assert not (tmp_path / "takeover.lock").exists()


def _fake_run(stdout=b""):
    def run(*args, **kwargs):
        return type("R", (), {"stdout": stdout})()
    return run


def test_port_owner_pids_netstat_win32(monkeypatch):
    monkeypatch.setattr("sys.platform", "win32")
    out = (b"  TCP    127.0.0.1:8080        0.0.0.0:0              LISTENING       4321\r\n"
           b"  TCP    0.0.0.0:5173          0.0.0.0:0              LISTENING       99\r\n"
           b"  TCP    127.0.0.1:8080        127.0.0.1:5000         ESTABLISHED     7\r\n")
    monkeypatch.setattr(sup.subprocess, "run", _fake_run(out))
    assert sup._port_owner_pids(8080) == {4321}
    assert sup._port_owner_pids(5173) == {99}


def test_port_owner_pids_ss_linux(monkeypatch):
    monkeypatch.setattr("sys.platform", "linux")
    out = (b"LISTEN 0 511 127.0.0.1:8080 0.0.0.0:* users:((\"python\",pid=1234,fd=5))\n"
           b"LISTEN 0 511 0.0.0.0:5173 0.0.0.0:* users:((\"python3\",pid=77,fd=3))\n")
    monkeypatch.setattr(sup.subprocess, "run", _fake_run(out))
    assert sup._port_owner_pids(8080) == {1234}
    assert sup._port_owner_pids(5173) == {77}


def test_port_owner_pids_tool_failure(monkeypatch):
    monkeypatch.setattr("sys.platform", "linux")
    def boom(*args, **kwargs):
        raise OSError("no ss")
    monkeypatch.setattr(sup.subprocess, "run", boom)
    assert sup._port_owner_pids(8080) == set()


def test_reap_own_port_owners_only_own_children(monkeypatch, tmp_path):
    monkeypatch.setattr(sup, "ROOT", tmp_path)
    monkeypatch.setattr(sup, "_port_owner_pids", lambda port: {111, 222, 333, os.getpid()} if port == 8080 else set())
    cmds = {
        111: "C:\\Python\\python.exe %s\\main.py" % tmp_path,
        222: "C:\\Python\\python.exe %s\\frontend_server.py" % tmp_path,
        333: "notepad.exe %s\\main.py" % tmp_path,
    }
    monkeypatch.setattr(sup, "_process_cmdline", lambda pid: cmds[pid])
    killed = []
    monkeypatch.setattr(sup.os, "kill", lambda pid, sig: killed.append(pid))
    sup._reap_own_port_owners()
    assert sorted(killed) == [111, 222]


def test_takeover_wait_reaps_and_timeout_reports_owners():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "launcher_supervisor.py"), encoding="utf-8") as fh:
        src = fh.read()
    assert "_reap_own_port_owners" in src and "_port_owner_pids" in src
    assert "Takeover timeout" in src and "owners" in src
    assert "elif r8 and r5:" in src


def test_takeover_failure_clears_stale_elevated_flag(monkeypatch, tmp_path):
    import sys
    import pytest
    flag = tmp_path / "restart-elevated.flag"
    monkeypatch.setattr(sup, "ELEVATED_FLAG", flag)
    monkeypatch.setattr(sup, "FLAG", tmp_path / "restart.flag")
    monkeypatch.setattr(sup, "TAKEOVER_LOCK", tmp_path / "takeover.lock")
    flag.write_text("elevated")
    monkeypatch.setattr(sys, "argv", ["launcher_supervisor.py", "--takeover"])
    monkeypatch.setattr(sup, "ready", lambda port: True)
    monkeypatch.setattr(sup, "_acquire_takeover_lock", lambda: True)
    monkeypatch.setattr(sup, "_release_takeover_lock", lambda: None)
    monkeypatch.setattr(sup, "_reap_own_port_owners", lambda: None)
    monkeypatch.setattr(sup, "_port_owner_pids", lambda port: set())
    ticks = {"n": 0}
    def fake_time():
        ticks["n"] += 1
        return ticks["n"] * 60.0
    monkeypatch.setattr(sup.time, "time", fake_time)
    monkeypatch.setattr(sup.time, "sleep", lambda s: None)
    with pytest.raises(SystemExit):
        sup.main()
    assert not flag.exists()


def test_takeover_loser_exit_keeps_elevated_flag(monkeypatch, tmp_path):
    import sys
    import pytest
    flag = tmp_path / "restart-elevated.flag"
    monkeypatch.setattr(sup, "ELEVATED_FLAG", flag)
    monkeypatch.setattr(sup, "FLAG", tmp_path / "restart.flag")
    monkeypatch.setattr(sup, "TAKEOVER_LOCK", tmp_path / "takeover.lock")
    flag.write_text("elevated")
    monkeypatch.setattr(sys, "argv", ["launcher_supervisor.py", "--takeover"])
    monkeypatch.setattr(sup, "ready", lambda port: True)
    monkeypatch.setattr(sup, "_acquire_takeover_lock", lambda: False)
    monkeypatch.setattr(sup, "_release_takeover_lock", lambda: None)
    monkeypatch.setattr(sup, "_reap_own_port_owners", lambda: None)
    monkeypatch.setattr(sup.time, "sleep", lambda s: None)
    with pytest.raises(SystemExit) as exc:
        sup.main()
    assert exc.value.code == 0
    assert flag.exists()
