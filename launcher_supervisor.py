"""Own the two production child processes; never kill unrelated port owners."""
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FLAG = ROOT / "restart.flag"
ELEVATED_FLAG = ROOT / "restart-elevated.flag"
TAKEOVER_LOCK = ROOT / "takeover.lock"
UI_BUILD_FILE = ROOT / "data" / "ui_build.json"

PORTS = (8080, 5173)
PROBE_TIMEOUT = 0.5
READY_POLL = 0.25
PROGRESS_EVERY = 5.0
STARTUP_ATTEMPTS = 3
HANG_TIMEOUT = 90.0
STOP_TIMEOUT = 10
RESPAWN_DELAY = 1.0


def flags_pending():
    return FLAG.exists() or ELEVATED_FLAG.exists()


def _say(message):
    print("[watchdog %s] %s" % (time.strftime("%H:%M:%S"), message), flush=True)


def stop(children):
    for child in children:
        try:
            if child.poll() is None:
                child.terminate()
        except OSError:
            pass
    for child in children:
        try:
            child.wait(timeout=STOP_TIMEOUT)
        except subprocess.TimeoutExpired:
            try:
                child.kill()
            except OSError:
                pass
            try:
                child.wait()
            except OSError:
                pass
        except OSError:
            pass


def ready(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/" + ("api/version" if port == 8080 else ""), timeout=PROBE_TIMEOUT) as response:
            return response.status == 200
    except OSError:
        return False


def _pid_alive(pid):
    # ВАЖНО: на Windows os.kill(pid, 0) семантически равен
    # GenerateConsoleCtrlEvent(CTRL_C_EVENT=0, pid) и рассылает CTRL+C
    # консольной группе (в т.ч. самому процессу) — см. issue #241.
    # Поэтому на nt проверяем pid через OpenProcess, без os.kill.
    if os.name == "nt":
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _acquire_takeover_lock():
    for _ in range(2):
        try:
            fd = os.open(str(TAKEOVER_LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                old = TAKEOVER_LOCK.read_text(encoding="ascii").strip()
                if old and not _pid_alive(int(old)):
                    TAKEOVER_LOCK.unlink()
                    continue
            except (OSError, ValueError):
                pass
            return False
        except OSError:
            return False
        try:
            os.write(fd, str(os.getpid()).encode("ascii"))
        finally:
            os.close(fd)
        return True
    return False


def _release_takeover_lock():
    try:
        TAKEOVER_LOCK.unlink()
    except OSError:
        pass


def _port_owner_pids(port):
    pids = set()
    try:
        if sys.platform == "win32":
            out = subprocess.run(["netstat", "-ano"], capture_output=True, timeout=10).stdout.decode("utf-8", "replace")
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[0] == "TCP" and parts[3] == "LISTENING" and parts[1].rsplit(":", 1)[-1] == str(port):
                    pids.add(int(parts[4]))
        else:
            out = subprocess.run(["ss", "-ltnp"], capture_output=True, timeout=10).stdout.decode("utf-8", "replace")
            for line in out.splitlines():
                if (":%d " % port) not in line:
                    continue
                for chunk in line.split("pid=")[1:]:
                    digits = chunk.split(",")[0].split(")")[0]
                    if digits.isdigit():
                        pids.add(int(digits))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return pids


def _process_cmdline(pid):
    try:
        if sys.platform == "win32":
            out = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "(Get-CimInstance Win32_Process -Filter 'ProcessId = %d').CommandLine" % pid],
                capture_output=True, timeout=10).stdout
            return out.decode("utf-8", "replace")
        with open("/proc/%d/cmdline" % pid, "rb") as fh:
            return fh.read().replace(b"\0", b" ").decode("utf-8", "replace")
    except OSError:
        return ""


def _reap_own_port_owners():
    root = str(ROOT)
    for port in (8080, 5173):
        for pid in _port_owner_pids(port):
            if pid == os.getpid():
                continue
            cmd = _process_cmdline(pid)
            if root in cmd and "python" in cmd.lower() and ("main.py" in cmd or "frontend_server.py" in cmd):
                try:
                    os.kill(pid, 15)
                except OSError:
                    pass


def _head_commit_date():
    """ISO-8601 commit datetime of HEAD (UTC), read-only; None если git недоступен."""
    try:
        proc = subprocess.run(["git", "log", "-1", "--format=%cI", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True, timeout=15)
        if proc.returncode != 0:
            return None
        return datetime.fromisoformat(proc.stdout.strip())
    except Exception:
        return None


def _frontend_stale_mtime():
    """Fallback (git недоступен): True if dist/index.html is missing or older than the newest source file."""
    index = ROOT / "dist" / "index.html"
    if not index.exists():
        return True
    dist_mtime = index.stat().st_mtime
    latest = dist_mtime
    for base in (ROOT / "src",):
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            if path.is_file():
                latest = max(latest, path.stat().st_mtime)
    for name in ("package.json", "package-lock.json", "vite.config.js", "index.html", "vite-rollback-plugin.js"):
        cfg = ROOT / name
        if cfg.is_file():
            latest = max(latest, cfg.stat().st_mtime)
    return latest > dist_mtime


def _frontend_stale():
    """True if dist/ отсутствует или собран раньше текущего HEAD-коммита (git-дата, tolerance 60 с).

    Та же семантика, что в core/updater/manager._frontend_stale: badge «dist старше кода» в UI
    и решение watchdog о пересборке больше не расходятся. Fallback на mtime — только если git недоступен.
    """
    index = ROOT / "dist" / "index.html"
    if not index.exists():
        return True
    head = _head_commit_date()
    if head is None:
        return _frontend_stale_mtime()
    built = datetime.fromtimestamp(index.stat().st_mtime, timezone.utc)
    return built < head - timedelta(seconds=60)


def _write_ui_build(state, started=None, finished=None):
    """Пишет data/ui_build.json — UI читает через /api/system/resources и показывает тост «Сборка UI… N сек»."""
    try:
        UI_BUILD_FILE.parent.mkdir(parents=True, exist_ok=True)
        payload = {"state": state, "started": started, "finished": finished}
        tmp = UI_BUILD_FILE.with_suffix(".json.tmp")
        tmp.write_text(__import__("json").dumps(payload), encoding="utf-8")
        tmp.replace(UI_BUILD_FILE)
    except OSError:
        pass


def _rebuild_frontend_if_stale():
    if not _frontend_stale():
        return
    _say("dist is stale — rebuilding frontend (npm run build)")
    started = time.time()
    _write_ui_build("building", started=started)
    npm = "npm.cmd" if os.name == "nt" else "npm"
    try:
        subprocess.run([npm, "run", "build"], cwd=ROOT, timeout=600, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        _say("frontend rebuild failed: %s" % exc)
    finally:
        _write_ui_build("done", started=started, finished=time.time())


def _spawn_children(dev=False):
    children = []
    for script in ("main.py", "frontend_server.py"):
        children.append(subprocess.Popen([sys.executable, str(ROOT / script)], cwd=ROOT))
    if dev:
        # Dev file-watcher: пересборка dist при изменении src на лету (только --dev).
        node = "node.cmd" if os.name == "nt" else "node"
        watcher = ROOT / "scripts" / "dev-watch.mjs"
        if watcher.is_file():
            children.append(subprocess.Popen([node, str(watcher)], cwd=ROOT))
        else:
            _say("dev-watch.mjs not found — file-watcher disabled")
    return children


def _ports_state():
    return {port: ready(port) for port in PORTS}


def _wait_children_ready(children, timeout=None, poll=None, progress_every=None):
    """Classify the start: 'ready', 'dead' (a child exited) or 'hang' (alive but silent).

    `timeout` is not a slowness threshold: a slow but live start keeps waiting and only
    reports progress. It exists to break a real hang, and it is consumed at most once.
    """
    budget = HANG_TIMEOUT if timeout is None else timeout
    interval = READY_POLL if poll is None else poll
    step = PROGRESS_EVERY if progress_every is None else progress_every
    started = time.time()
    reported = started
    while True:
        if any(child.poll() is not None for child in children):
            return "dead"
        if all(ready(port) for port in PORTS):
            return "ready"
        now = time.time()
        if now - started >= budget:
            return "hang"
        if now - reported >= step:
            reported = now
            _say("still starting %.0fs %s" % (now - started, _ports_state()))
        time.sleep(interval)


def _start_children_with_retry(dev=False):
    for attempt in range(1, STARTUP_ATTEMPTS + 1):
        started = time.time()
        # dev пробрасываем только при --dev, чтобы no-arg mock'и _spawn_children в тестах работали
        children = _spawn_children(dev=dev) if dev else _spawn_children()
        _say("started Core/UI%s (attempt %d/%d)" % (" + dev-watcher" if dev else "", attempt, STARTUP_ATTEMPTS))
        outcome = _wait_children_ready(children)
        if outcome == "ready":
            _say("Core/UI ready in %.1fs %s" % (time.time() - started, _ports_state()))
            return children
        _say("Core/UI %s after %.1fs %s (attempt %d/%d)"
             % (outcome, time.time() - started, _ports_state(), attempt, STARTUP_ATTEMPTS))
        stop(children)
        if outcome == "hang":
            break
        if attempt < STARTUP_ATTEMPTS:
            time.sleep(2)
    return []


def main():
    takeover = "--takeover" in sys.argv
    dev = "--dev" in sys.argv
    lock_held = False
    children = []
    supervised = False
    loser_exit = False
    try:
        if takeover:
            lock_held = _acquire_takeover_lock()
        if ready(8080) or ready(5173):
            if not takeover:
                raise SystemExit("Existing server detected. Stop the old launcher/core/UI before starting.")
            deadline = time.time() + 90
            last_reap = 0.0
            while time.time() < deadline:
                r8, r5 = ready(8080), ready(5173)
                if not lock_held:
                    lock_held = _acquire_takeover_lock()
                if lock_held:
                    if not r8 and not r5:
                        break
                    if time.time() - last_reap >= 10:
                        last_reap = time.time()
                        _reap_own_port_owners()
                elif r8 and r5:
                    break
                time.sleep(0.5)
            else:
                busy = [p for p in (8080, 5173) if ready(p)]
                owners = {p: sorted(_port_owner_pids(p)) for p in busy}
                raise SystemExit("Takeover timeout: old instance still holds the ports %s (owners %s)." % (busy, owners))
            if ready(8080) or ready(5173):
                loser_exit = True
                raise SystemExit(0)
            time.sleep(1)
            if ready(8080) or ready(5173):
                loser_exit = True
                raise SystemExit(0)
        opened = False
        first = True
        supervised = True
        while True:
            if not first and ELEVATED_FLAG.exists():
                ELEVATED_FLAG.unlink(missing_ok=True)
                stop(children)
                children = []
                raise SystemExit(0)
            first = False
            FLAG.unlink(missing_ok=True)
            ELEVATED_FLAG.unlink(missing_ok=True)
            _rebuild_frontend_if_stale()
            children = _start_children_with_retry(dev)
            if not children:
                raise SystemExit("Core/UI startup failed; inspect console output.")
            if not opened:
                import webbrowser
                webbrowser.open("http://127.0.0.1:5173")
                opened = True
            while not flags_pending() and all(child.poll() is None for child in children):
                time.sleep(1)
            _say("restart requested by flag" if flags_pending() else "Core/UI process exited")
            if ELEVATED_FLAG.exists():
                ELEVATED_FLAG.unlink(missing_ok=True)
                stop(children)
                children = []
                raise SystemExit(0)
            stopping = time.time()
            stop(children)
            children = []
            _say("Core/UI stopped in %.1fs" % (time.time() - stopping))
            time.sleep(RESPAWN_DELAY)
    finally:
        stop(children)
        if takeover and not supervised and not loser_exit:
            ELEVATED_FLAG.unlink(missing_ok=True)
        if lock_held:
            _release_takeover_lock()


if __name__ == "__main__":
    main()
