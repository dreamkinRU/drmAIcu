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
    assert state["supported"] is False and state["muted"] is None and state["devices"] == [] and state["admin"] is False


def test_mic_power_state_parses_json(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    monkeypatch.setattr(rs, "_is_admin", lambda: False)
    payload = '{"supported":true,"muted":false,"device":"Mic (USB)","devices":[{"name":"Mic (USB)","ok":true},{"name":"Mic (BT)","ok":false}]}'
    monkeypatch.setattr(rs, "_run_powershell", lambda script, timeout=20: (payload, 0))
    state = rs.mic_power_state()
    assert state["supported"] is True and state["muted"] is False and state["device"] == "Mic (USB)"
    assert state["devices"] == [{"name": "Mic (USB)", "ok": True}, {"name": "Mic (BT)", "ok": False}]
    assert state["admin"] is False


def test_mic_power_filter_matches_headsets_and_admin_hint(monkeypatch):
    script = rs._mic_power_script("mute")
    assert "гарнитура" in script and "headset" in script
    monkeypatch.setattr(rs.sys, "platform", "win32")
    monkeypatch.setattr(rs, "_is_admin", lambda: False)
    monkeypatch.setattr(rs, "_run_powershell", lambda script, timeout=30: ("ERR:Access is denied\n{\"supported\":true,\"muted\":true,\"devices\":[]}", 4))
    res = rs.mic_power_set(True)
    assert res["success"] is True and res["code"] == "privacy_only" and res["admin"] is False
    assert "UAC" in res["pnp_error"]


def test_mic_power_script_covers_all_classes_and_devices():
    for action in ("query", "mute", "unmute"):
        script = rs._mic_power_script(action)
        assert "AudioEndpoint" in script
        assert "Get-PnpDevice" in script
    assert "foreach" in rs._mic_power_script("mute") and "Disable-PnpDevice" in rs._mic_power_script("mute")
    assert "foreach" in rs._mic_power_script("unmute") and "Enable-PnpDevice" in rs._mic_power_script("unmute")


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
        return ("OK\n{\"supported\":true,\"muted\":true,\"device\":\"Mic\",\"devices\":[{\"name\":\"Mic\",\"ok\":false}],\"privacy\":\"Allow\",\"privacy_hkcu\":\"Deny\"}", 0)
    monkeypatch.setattr(rs, "_run_powershell", fake)
    res = rs.mic_power_set(True)
    assert res["success"] is True and res["muted"] is True
    assert "Disable-PnpDevice" in calls[0] and "foreach" in calls[0]
    assert calls[0].count("Get-PnpDevice") >= 2  # set + inline query in one run


def test_mic_power_set_no_device(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    calls = []
    monkeypatch.setattr(rs, "_run_powershell", lambda script, timeout=20: (calls.append(script) or ("NO_DEVICE\n{\"supported\":true,\"muted\":true,\"devices\":[],\"privacy\":\"Allow\",\"privacy_hkcu\":\"Deny\"}", 0)))
    res = rs.mic_power_set(True)
    assert res["success"] is True and res["code"] == "privacy_only" and res["muted"] is True
    assert "'Deny'" in calls[0] and "HKCU" in calls[0]
    assert calls[0].index("'Deny'") < calls[0].index("Get-PnpDevice")
    assert "exit 3" not in calls[0] and "exit 4" not in calls[0]


def test_mic_power_set_ps_error(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    monkeypatch.setattr(rs, "_run_powershell", lambda script, timeout=20: ("ERR:Access is denied\n{\"supported\":true,\"muted\":true,\"devices\":[]}", 4))
    res = rs.mic_power_set(False)
    assert res["success"] is True and res["code"] == "privacy_only" and "Access is denied" in res["pnp_error"]


def test_mic_power_set_non_windows(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "linux")
    res = rs.mic_power_set(True)
    assert res["success"] is False and res["code"] == "not_windows"


def test_mic_power_set_powershell_unavailable(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    monkeypatch.setattr(rs, "_run_powershell", lambda script, timeout=20: None)
    res = rs.mic_power_set(True)
    assert res["success"] is False and res["code"] == "powershell_unavailable"


def test_mic_power_filter_matches_audioendpoint_capture():
    for action in ("query", "mute", "unmute"):
        script = rs._mic_power_script(action)
        assert "AudioEndpoint" in script and "$play" in script
        assert "array" in script and "mic" in script and "\u043c\u0430\u0441\u0441\u0438\u0432" in script
    assert "\\bmic\\b" in rs._mic_power_script("query")
    assert "USB Audio Device" not in script  # matched via class, not by name


def test_mic_power_script_retry_and_partial_check():
    for action in ("mute", "unmute"):
        script = rs._mic_power_script(action)
        assert script.count("Start-Sleep") == 1
        assert "PARTIAL" in script and "$ids -contains $_.InstanceId" in script


def test_mic_power_state_parses_privacy(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    monkeypatch.setattr(rs, "_is_admin", lambda: True)
    payload = '{"supported":true,"muted":false,"device":"Mic","devices":[],"privacy":"Deny"}'
    monkeypatch.setattr(rs, "_run_powershell", lambda script, timeout=20: (payload, 0))
    state = rs.mic_power_state()
    assert state["privacy"] == "Deny" and state["admin"] is True


def test_mic_power_set_partial_unmute_reboot_required(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    monkeypatch.setattr(rs, "_is_admin", lambda: True)
    monkeypatch.setattr(rs, "_run_powershell", lambda script, timeout=30: ("PARTIAL\n{\"supported\":true,\"muted\":true,\"devices\":[]}", 0))
    res = rs.mic_power_set(False)
    assert res["success"] is True and res["partial"] is True and res["reboot_required"] is True
    res_m = rs.mic_power_set(True)
    assert res_m["success"] is True and res_m["reboot_required"] is False


def test_mic_power_set_unmute_admin_restores_privacy(monkeypatch):
    monkeypatch.setattr(rs.sys, "platform", "win32")
    calls = []
    def fake(script, timeout=30):
        calls.append(script)
        return ("OK", 0)
    monkeypatch.setattr(rs, "_run_powershell", fake)
    monkeypatch.setattr(rs, "_is_admin", lambda: True)
    rs.mic_power_set(False)
    assert "HKLM" in calls[0] and "HKCU" in calls[0] and "Remove-ItemProperty" in calls[0] and "'Deny'" not in calls[0]
    calls.clear()
    rs.mic_power_set(True)
    assert "HKCU" in calls[0] and "'Deny'" in calls[0]
    assert "HKLM" in calls[0] and "'Deny'" in calls[0]
    calls.clear()
    monkeypatch.setattr(rs, "_is_admin", lambda: False)
    rs.mic_power_set(True)
    head = calls[0].split("Get-PnpDevice")[0]
    assert "HKLM" not in head and "HKCU" in calls[0] and "'Deny'" in calls[0]
    calls.clear()
    monkeypatch.setattr(rs, "_is_admin", lambda: False)
    rs.mic_power_set(False)
    head = calls[0].split("Get-PnpDevice")[0]
    assert "HKLM" not in head and "Remove-ItemProperty" in calls[0]


def test_mic_power_uses_configmanager_errorcode():
    for action in ("query", "mute", "unmute"):
        script = rs._mic_power_script(action)
        assert "ConfigManagerErrorCode" in script
        assert "$_.Status" not in script
