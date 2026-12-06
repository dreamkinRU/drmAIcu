# -*- coding: utf-8 -*-
"""RESTART-SLOW-STARTUP: watchdog не убивает живой, но ещё стартующий Core/UI.

Баговый сценарий: `_wait_children_ready` ждал ровно 40 * 0.5s = 20s, после чего
`_start_children_with_retry` убивал оба живых процесса и запускал их заново
(3 попытки ≈ минута). На Windows (антивирус, MEGA) холодный старт легко
превышает 20s — отсюда «рестарт начинается почти через минуту» и ощущение,
что панель не поднимается.

Новая семантика: единственный быстрый сигнал падения — exit дочернего процесса
(retry за секунды), медленный старт не является падением, а таймер остаётся
только страховкой от зависания и расходуется максимум один раз.
"""
import io
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sup = pytest.importorskip("launcher_supervisor")


class FakeChild:
    def __init__(self, alive=True):
        self.alive = alive
        self.terminated = False
        self.killed = False

    def poll(self):
        return None if self.alive and not (self.terminated or self.killed) else 0

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        return 0


class FakePorts:
    """ready(port) становится True после `after_probes` опросов порта."""

    def __init__(self, after_probes=0):
        self.after = after_probes
        self.probes = 0

    def __call__(self, port):
        self.probes += 1
        return self.probes > self.after


def test_startup_constants_are_sane():
    assert sup.PORTS == (8080, 5173)
    assert 0 < sup.PROBE_TIMEOUT <= 1.0, "опрос порта не должен растягивать цикл ожидания"
    assert 0 < sup.READY_POLL <= 1.0
    assert 60.0 <= sup.HANG_TIMEOUT <= 120.0, "потолок только для зависания, а не для медленного старта"
    assert sup.STARTUP_ATTEMPTS == 3
    assert 0 < sup.STOP_TIMEOUT <= 15


def test_slow_start_is_reported_ready(monkeypatch):
    monkeypatch.setattr(sup, "ready", FakePorts(after_probes=60))
    children = [FakeChild(), FakeChild()]
    assert sup._wait_children_ready(children, timeout=5.0, poll=0.002,
                                    progress_every=3600.0) == "ready"
    assert not children[0].terminated and not children[1].terminated


def test_exited_child_is_dead_not_slow(monkeypatch):
    monkeypatch.setattr(sup, "ready", FakePorts(after_probes=10 ** 6))
    children = [FakeChild(alive=False), FakeChild()]
    assert sup._wait_children_ready(children, timeout=30.0, poll=0.01) == "dead"


def test_alive_but_silent_is_hang_after_ceiling(monkeypatch):
    monkeypatch.setattr(sup, "ready", FakePorts(after_probes=10 ** 6))
    children = [FakeChild(), FakeChild()]
    assert sup._wait_children_ready(children, timeout=0.05, poll=0.005,
                                    progress_every=3600.0) == "hang"


def test_slow_start_is_not_killed_and_not_respawned(monkeypatch):
    spawns = []
    stops = []
    children = [FakeChild(), FakeChild()]

    def spawn():
        spawns.append(children)
        return children

    monkeypatch.setattr(sup, "_spawn_children", spawn)
    monkeypatch.setattr(sup, "stop", lambda kids: stops.append(list(kids)))
    monkeypatch.setattr(sup, "ready", FakePorts(after_probes=60))
    monkeypatch.setattr(sup, "HANG_TIMEOUT", 5.0)
    monkeypatch.setattr(sup, "READY_POLL", 0.002)
    monkeypatch.setattr(sup, "PROGRESS_EVERY", 3600.0)

    assert sup._start_children_with_retry() is children
    assert len(spawns) == 1, "живой процесс не должен перезапускаться из-за медленного старта"
    assert stops == []
    assert not any(child.terminated for child in children)


def test_dead_child_retried_and_bounded(monkeypatch):
    spawns = []
    stops = []

    def spawn():
        spawns.append(1)
        return [FakeChild(alive=False), FakeChild()]

    monkeypatch.setattr(sup, "_spawn_children", spawn)
    monkeypatch.setattr(sup, "stop", lambda kids: stops.append(list(kids)))
    monkeypatch.setattr(sup, "ready", FakePorts(after_probes=0))
    monkeypatch.setattr(sup.time, "sleep", lambda _s: None)

    assert sup._start_children_with_retry() == []
    assert len(spawns) == sup.STARTUP_ATTEMPTS
    assert len(stops) == sup.STARTUP_ATTEMPTS


def test_hang_is_not_retried_three_times(monkeypatch):
    spawns = []
    stops = []

    def spawn():
        spawns.append(1)
        return [FakeChild(), FakeChild()]

    monkeypatch.setattr(sup, "_spawn_children", spawn)
    monkeypatch.setattr(sup, "stop", lambda kids: stops.append(list(kids)))
    monkeypatch.setattr(sup, "ready", FakePorts(after_probes=10 ** 6))
    monkeypatch.setattr(sup, "HANG_TIMEOUT", 0.05)
    monkeypatch.setattr(sup, "READY_POLL", 0.005)
    monkeypatch.setattr(sup, "PROGRESS_EVERY", 3600.0)
    monkeypatch.setattr(sup.time, "sleep", lambda _s: None)

    assert sup._start_children_with_retry() == []
    assert len(spawns) == 1, "зависание не должно раскручиваться в три полных ожидания"
    assert len(stops) == 1


def test_watchdog_reports_startup_progress(monkeypatch, capsys):
    monkeypatch.setattr(sup, "_spawn_children", lambda: [FakeChild(), FakeChild()])
    monkeypatch.setattr(sup, "stop", lambda kids: None)
    monkeypatch.setattr(sup, "ready", FakePorts(after_probes=3))
    monkeypatch.setattr(sup, "HANG_TIMEOUT", 5.0)
    monkeypatch.setattr(sup, "READY_POLL", 0.002)
    monkeypatch.setattr(sup, "PROGRESS_EVERY", 0.001)

    sup._start_children_with_retry()
    out = capsys.readouterr().out
    assert "[watchdog" in out
    assert "started Core/UI" in out and "ready in" in out
    assert "still starting" in out, "медленный старт должен быть виден в окне watchdog"


def test_core_binds_port_before_engine_warmup():
    src = io.open(os.path.join(ROOT, "main.py"), encoding="utf-8").read()
    assert "threading.Thread(target=get_engine" in src, "прогрев движка обязан идти вне старта порта"
    assert "ui.timer(0.1, load_models, once=True)" in src, "опрос Ollama не должен блокировать старт панели"


def test_core_and_ui_have_port_precheck():
    """Регрессия: занятый порт ронял ui.run/uvicorn proactor AssertionError → core не поднимался,
    прокси 5173 отвечал 503 «Core unavailable». Pre-bind check с понятным выходом (SystemExit 2)."""
    import io
    main_src = io.open(os.path.join(ROOT, "main.py"), encoding="utf-8", newline="").read()
    ui_src = io.open(os.path.join(ROOT, "frontend_server.py"), encoding="utf-8", newline="").read()
    assert "_s.bind(('127.0.0.1', 8080))" in main_src and "PORT 8080 BUSY" in main_src
    assert "_s.bind(('127.0.0.1', 5173))" in ui_src and "PORT 5173 BUSY" in ui_src
    # без SO_REUSEADDR: на Windows он позволил бы отбить занятый порт у чужого процесса
    for src in (main_src, ui_src):
        assert "setsockopt" not in src  # без SO_REUSEADDR: на Windows он позволил бы отбить занятый порт


def test_main_py_rerun_guard_blocks_nicegui_404_reexec():
    """NiceGUI 404-обработчик перезапускает main.py в том же процессе через
    runpy.run_path(sys.argv[0], run_name='__main__'). Повторный pre-bind падает
    (порт держит сам живой сервер) и SystemExit(2) валит весь core после рестарта.
    Sentinel DRMAICU_CORE_MAIN_ENTERED должен отсекать такой re-exec до pre-bind."""
    main_src = io.open(os.path.join(ROOT, "main.py"), encoding="utf-8", newline="").read()
    assert "DRMAICU_CORE_MAIN_ENTERED" in main_src
    assert "not _reexec_guard" in main_src
    guard_pos = main_src.index("_reexec_guard =")
    bind_pos = main_src.index("_s.bind(('127.0.0.1', 8080))")
    assert guard_pos < bind_pos, "sentinel-guard должен стоять раньше pre-bind порта 8080"
