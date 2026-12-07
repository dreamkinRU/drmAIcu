import importlib

rsys = importlib.import_module("api.routes_system")


def test_resources_payload_has_shell_fields(monkeypatch):
    monkeypatch.setattr(rsys, "_get_ram_gb", lambda: (12.4, 32.0))
    monkeypatch.setattr(rsys, "_get_vram_total_gb", lambda: 8.0)
    monkeypatch.setattr(rsys, "_get_vram_used_gb", lambda: 6.1)
    monkeypatch.setattr(rsys, "_get_cpu_percent", lambda: 23.0)
    monkeypatch.setattr(rsys, "_get_disks", lambda: [
        {"device": "C:", "mountpoint": "C:\\", "total_gb": 500.0, "used_gb": 210.0, "free_gb": 290.0, "percent": 42.0},
    ])
    monkeypatch.setattr(rsys, "_get_net_bytes", lambda: {"recv": 1000, "sent": 500})
    monkeypatch.setattr(rsys, "_get_uptime_seconds", lambda: 8076)
    rsys._RES_CACHE["data"] = None
    rsys._RES_CACHE["ts"] = 0.0
    payload = rsys.s_sys_resources().body
    import json
    data = json.loads(payload)
    assert data["ram_used_gb"] == 12.4
    assert data["cpu_percent"] == 23.0
    assert data["disks"][0]["device"] == "C:"
    assert data["disks"][0]["percent"] == 42.0
    assert data["net"] == {"recv": 1000, "sent": 500}
    assert data["uptime_seconds"] == 8076


def test_disk_helpers_degrade_gracefully(monkeypatch):
    def boom(*a, **kw):
        raise OSError("no shell")
    monkeypatch.setattr(rsys, "_try_psutil", lambda: None)
    monkeypatch.setattr(rsys.sys, "platform", "win32")
    monkeypatch.setattr(rsys.subprocess, "run", boom)
    assert rsys._get_disks() == []
    assert rsys._get_net_bytes() is None
    assert rsys._get_uptime_seconds() is None


def test_posix_helpers_return_real_values():
    if rsys.sys.platform == "win32":
        return
    disks = rsys._get_disks()
    assert isinstance(disks, list)
    for d in disks:
        assert set(d) == {"device", "mountpoint", "total_gb", "used_gb", "free_gb", "percent"}
    net = rsys._get_net_bytes()
    assert net is None or (net["recv"] >= 0 and net["sent"] >= 0)
    uptime = rsys._get_uptime_seconds()
    assert uptime is None or uptime > 0


def test_cpu_percent_returns_number_or_none():
    value = rsys._get_cpu_percent()
    assert value is None or (0.0 <= value <= 100.0)


def test_netstat_en_parse_header_row(monkeypatch):
    out = "                Received            Sent\nBytes           12345               6789\n"
    class R:
        stdout = out
    monkeypatch.setattr(rsys, "_try_psutil", lambda: None)
    monkeypatch.setattr(rsys.sys, "platform", "win32")
    monkeypatch.setattr(rsys.subprocess, "run", lambda *a, **kw: R())
    assert rsys._get_net_bytes() == {"recv": 12345, "sent": 6789}


def test_netstat_ru_parse(monkeypatch):
    out = "                Получено          Отправлено\nБайты           111               222\n"
    class R:
        stdout = out
    monkeypatch.setattr(rsys, "_try_psutil", lambda: None)
    monkeypatch.setattr(rsys.sys, "platform", "win32")
    monkeypatch.setattr(rsys.subprocess, "run", lambda *a, **kw: R())
    assert rsys._get_net_bytes() == {"recv": 111, "sent": 222}


def test_netstat_bytes_row_fallback(monkeypatch):
    out = "Interface Statistics\n\n                Received            Sent\nBytes       1 234 567        890\n"
    class R:
        stdout = out
    monkeypatch.setattr(rsys, "_try_psutil", lambda: None)
    monkeypatch.setattr(rsys.sys, "platform", "win32")
    monkeypatch.setattr(rsys.subprocess, "run", lambda *a, **kw: R())
    assert rsys._get_net_bytes() == {"recv": 1234567, "sent": 890}


def test_cpu_wmic_parse(monkeypatch):
    out = "LoadPercentage\n42\n"
    class R:
        stdout = out
    monkeypatch.setattr(rsys, "_try_psutil", lambda: None)
    monkeypatch.setattr(rsys.sys, "platform", "win32")
    monkeypatch.setattr(rsys.subprocess, "run", lambda *a, **kw: R())
    assert rsys._get_cpu_percent() == 42.0
def test_netstat_ru_cp866_bytes(monkeypatch):
    out = ("Статистика интерфейса\r\n\r\n"
           "                Получено          Отправлено\r\n"
           "Байты           1 234 567        890\r\n")
    class R:
        stdout = out.encode("cp866")
    monkeypatch.setattr(rsys, "_try_psutil", lambda: None)
    monkeypatch.setattr(rsys.sys, "platform", "win32")
    monkeypatch.setattr(rsys.subprocess, "run", lambda *a, **kw: R())
    assert rsys._get_net_bytes() == {"recv": 1234567, "sent": 890}


def test_netstat_en_cp866_bytes(monkeypatch):
    out = "Interface Statistics\r\n\r\n                Received            Sent\r\nBytes           12345               6789\r\n"
    class R:
        stdout = out.encode("cp866")
    monkeypatch.setattr(rsys, "_try_psutil", lambda: None)
    monkeypatch.setattr(rsys.sys, "platform", "win32")
    monkeypatch.setattr(rsys.subprocess, "run", lambda *a, **kw: R())
    assert rsys._get_net_bytes() == {"recv": 12345, "sent": 6789}


def test_cpu_wmic_utf16_bytes(monkeypatch):
    class R:
        stdout = "LoadPercentage\r\n42\r\n".encode("utf-16")
    monkeypatch.setattr(rsys, "_try_psutil", lambda: None)
    monkeypatch.setattr(rsys.sys, "platform", "win32")
    monkeypatch.setattr(rsys.subprocess, "run", lambda *a, **kw: R())
    assert rsys._get_cpu_percent() == 42.0


def test_obs_vram_sample_cached(monkeypatch):
    # nvidia-smi не должен спавниться чаще TTL: второй вызов в пределах кэша — без subprocess.
    from core import obs
    obs._VRAM_SAMPLE_CACHE.update({'value': None, 'ts': 0.0})
    calls = []
    class R:
        returncode = 0
        stdout = '1234, 8192\n'
    def fake_run(*a, **kw):
        calls.append(1)
        return R()
    monkeypatch.setattr(obs.subprocess, 'run', fake_run)
    first = obs._sample_vram()
    second = obs._sample_vram()
    assert first == second and first['supported'] is True
    assert len(calls) == 1, "nvidia-smi must be served from cache within TTL"
    obs._VRAM_SAMPLE_CACHE['ts'] -= obs._VRAM_SAMPLE_TTL + 0.1
    obs._sample_vram()
    assert len(calls) == 2, "expired cache must resample"
