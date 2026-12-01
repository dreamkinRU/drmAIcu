"""Own the two production child processes; never kill unrelated port owners."""
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FLAG = ROOT / "restart.flag"
ELEVATED_FLAG = ROOT / "restart-elevated.flag"
TAKEOVER_LOCK = ROOT / "takeover.lock"


def flags_pending():
    return FLAG.exists() or ELEVATED_FLAG.exists()


def stop(children):
    for child in children:
        try:
            if child.poll() is None:
                child.terminate()
        except OSError:
            pass
    for child in children:
        try:
            child.wait(timeout=10)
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
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/" + ("api/version" if port == 8080 else ""), timeout=1) as response:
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


def _spawn_children():
    children = []
    for script in ("main.py", "frontend_server.py"):
        children.append(subprocess.Popen([sys.executable, str(ROOT / script)], cwd=ROOT))
    return children


def _wait_children_ready(children):
    for _ in range(40):
        if any(child.poll() is not None for child in children):
            return False
        if ready(8080) and ready(5173):
            return True
        time.sleep(0.5)
    return False


def _start_children_with_retry():
    for attempt in range(3):
        children = _spawn_children()
        if _wait_children_ready(children):
            return children
        stop(children)
        if attempt < 2:
            time.sleep(2)
    return []


def main():
    takeover = "--takeover" in sys.argv
    lock_held = False
    children = []
    try:
        if takeover:
            lock_held = _acquire_takeover_lock()
        if ready(8080) or ready(5173):
            if not takeover:
                raise SystemExit("Existing server detected. Stop the old launcher/core/UI before starting.")
            deadline = time.time() + 90
            while time.time() < deadline:
                r8, r5 = ready(8080), ready(5173)
                if r8 and r5 and not lock_held:
                    break
                if not r8 and not r5:
                    if not lock_held:
                        lock_held = _acquire_takeover_lock()
                    if lock_held:
                        break
                time.sleep(0.5)
            else:
                raise SystemExit("Takeover timeout: old instance still holds the ports.")
            if ready(8080) or ready(5173):
                raise SystemExit(0)
            time.sleep(1)
            if ready(8080) or ready(5173):
                raise SystemExit(0)
        opened = False
        first = True
        while True:
            if not first and ELEVATED_FLAG.exists():
                ELEVATED_FLAG.unlink(missing_ok=True)
                stop(children)
                children = []
                raise SystemExit(0)
            first = False
            FLAG.unlink(missing_ok=True)
            ELEVATED_FLAG.unlink(missing_ok=True)
            children = _start_children_with_retry()
            if not children:
                raise SystemExit("Core/UI startup failed; inspect console output.")
            if not opened:
                import webbrowser
                webbrowser.open("http://127.0.0.1:5173")
                opened = True
            while not flags_pending() and all(child.poll() is None for child in children):
                time.sleep(1)
            if ELEVATED_FLAG.exists():
                ELEVATED_FLAG.unlink(missing_ok=True)
                stop(children)
                children = []
                raise SystemExit(0)
            stop(children)
            children = []
            time.sleep(1)
    finally:
        stop(children)
        if lock_held:
            _release_takeover_lock()


if __name__ == "__main__":
    main()
