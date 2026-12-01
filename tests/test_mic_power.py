import importlib

import pytest

rs = importlib.import_module("api.routes_system")


def test_mic_power_script_actions_validated():
    for action in ("query", "mute", "unmute"):
        assert "Get-PnpDevice" in rs._mic_power_script(action)
    with pytest.raises(ValueError):
        rs._mic_power_script("evil'; Remove-Item C: -Recurse; '")


def test_mic_power_script_verbs():
    assert "Disable-PnpDevice" in rs._mic_power_script("mute")
    assert "Enable-PnpDevice" in rs._mic_power_script("unmute")
    assert "Disable-PnpDevice" not in rs._mic_power_script("unmute")


def test_mic_power_state_non_windows(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "linux")
    state = rs.mic_power_state()
    assert state["supported"] is False and state["muted"] is None


def test_mic_power_state_parses_json(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    monkeypatch.setattr(rs, "_run_powershell", lambda script, timeout=20: ('{"supported":true,"muted":true,"device":"Mic (USB)"}', 0))
    assert rs.mic_power_state() == {"supported": True, "muted": True, "device": "Mic (USB)"}


def test_mic_power_state_garbage(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    monkeypatch.setattr(rs, "_run_powershell", lambda script, timeout=20: ("not json", 0))
    state = rs.mic_power_state()
    assert state["supported"] is True and state["muted"] is None and "error" in state


def test_mic_power_set_ok(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    calls = []
    def fake(script, timeout=20):
        calls.append(script)
        return ("OK", 0)
    monkeypatch.setattr(rs, "_run_powershell", fake)
    monkeypatch.setattr(rs, "mic_power_state", lambda: {"supported": True, "muted": True, "device": "Mic"})
    res = rs.mic_power_set(True)
    assert res["success"] is True and res["muted"] is True and res["device"] == "Mic"
    assert "Disable-PnpDevice" in calls[0]


def test_mic_power_set_no_device(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    monkeypatch.setattr(rs, "_run_powershell", lambda script, timeout=20: ("NO_DEVICE", 3))
    res = rs.mic_power_set(True)
    assert res["success"] is False and res["code"] == "no_device"


def test_mic_power_set_ps_error(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    monkeypatch.setattr(rs, "_run_powershell", lambda script, timeout=20: ("ERR:Access is denied", 4))
    res = rs.mic_power_set(False)
    assert res["success"] is False and res["code"] == "ps_failed" and "Access is denied" in res["error"]


def test_mic_power_set_non_windows(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "linux")
    res = rs.mic_power_set(True)
    assert res["success"] is False and res["code"] == "not_windows"


def test_mic_power_set_powershell_unavailable(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    monkeypatch.setattr(rs, "_run_powershell", lambda script, timeout=20: None)
    res = rs.mic_power_set(True)
    assert res["success"] is False and res["code"] == "powershell_unavailable"
