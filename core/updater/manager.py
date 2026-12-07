# -*- coding: utf-8 -*-
"""Безопасный менеджер обновлений drmAIcu.

Update Manager намеренно отделён от Repos Sync: он никогда не делает add,
commit, push, rebase или reset. Локальные изменения сохраняются в отдельную
refs/drmaicu/update-backups/<id> и восстанавливаются через stash apply --index.
"""
import copy
import json
import ast
from core.updater import history as _upd_history
from version import VERSION as RUNNING_VERSION
import hashlib
import os
import re
import shutil
import subprocess
import stat
import sys
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
import uuid
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_LOCK = threading.RLock()
_REBUILD_LOCK = threading.Lock()  # non-blocking: повторный rebuild сразу получает 409, а не висит в очереди
_PROCESS_LOCK_HELD = {"held": False}
_REMOTE_REFRESH_LOCK = threading.Lock()
_REMOTE_REFRESH = {"ts": 0.0, "busy": False}
_ALLOWED_REMOTE_HOST = "github.com"
_ALLOWED_REMOTE_PATH = "/dreamkinRU/drmAIcu"
_PR_LOCK = threading.Lock()
_PR_CACHE = {"ts": 0.0, "busy": False, "data": None, "error": None, "source": None}
_PR_FETCH_ERROR = {"msg": None, "source": None}
_PR_MIN_INTERVAL = 30.0
_CHECKS_CACHE = {}  # head sha -> {"checks": [(name, bucket)], "ts": monotonic, "pending": bool}
_CHECKS_DONE_TTL = 60.0
_CHECKS_PENDING_TTL = 15.0
_VERSIONS_SNAPSHOT = {"data": None, "ts": 0.0, "busy": False, "rev": 0, "consumer_ts": 0.0}
_VERSIONS_SNAPSHOT_LOCK = threading.Lock()
_VERSIONS_SNAPSHOT_TTL = 3.0
_VERSIONS_POLL_INTERVAL = 5.0
_VERSIONS_POLLER_IDLE_AFTER = 60.0
_POLLER_START_LOCK = threading.Lock()
_POLLER_THREAD = None


def _snapshot_ttl():
    """TTL снапшота: пока фоновый поллер жив, он — единственный писатель, и TTL
    растягивается на интервал поллера (каждый GET читает готовый словарь)."""
    thread = _POLLER_THREAD
    if thread is not None and thread.is_alive():
        return max(_VERSIONS_SNAPSHOT_TTL, _VERSIONS_POLL_INTERVAL + 1.0)
    return _VERSIONS_SNAPSHOT_TTL


def _versions_poller_tick():
    """Один тик фонового поллера: пересчитывает снапшот только пока есть живые
    потребители UI; без них (local-first простое) — ноль работы."""
    now = time.monotonic()
    with _VERSIONS_SNAPSHOT_LOCK:
        snap = _VERSIONS_SNAPSHOT
        if snap["busy"]:
            return
        if not snap["consumer_ts"] or (now - snap["consumer_ts"]) > _VERSIONS_POLLER_IDLE_AFTER:
            return
        snap["busy"] = True
    try:
        result = manager._versions_uncached(refresh_remote=True, force_prs=False)
    except Exception:
        with _VERSIONS_SNAPSHOT_LOCK:
            _VERSIONS_SNAPSHOT["busy"] = False
        return
    _store_versions_snapshot(result)


def _versions_poller_loop():
    while True:
        time.sleep(_VERSIONS_POLL_INTERVAL)
        try:
            _versions_poller_tick()
        except Exception:
            pass


def ensure_versions_poller():
    """Ленивый старт daemon-поллера (идемпотентно); помечает активного потребителя."""
    global _POLLER_THREAD
    with _VERSIONS_SNAPSHOT_LOCK:
        _VERSIONS_SNAPSHOT["consumer_ts"] = time.monotonic()
    if _POLLER_THREAD is not None and _POLLER_THREAD.is_alive():
        return
    with _POLLER_START_LOCK:
        if _POLLER_THREAD is not None and _POLLER_THREAD.is_alive():
            return
        thread = threading.Thread(target=_versions_poller_loop, name="versions-poller", daemon=True)
        _POLLER_THREAD = thread
        try:
            thread.start()
        except (RuntimeError, OSError):
            _POLLER_THREAD = None


def _store_versions_snapshot(result):
    """Атомарная запись снапшота; rev растёт только при фактическом изменении данных
    (это ETag собственного API и триггер SSE)."""
    with _VERSIONS_SNAPSHOT_LOCK:
        snap = _VERSIONS_SNAPSHOT
        try:
            changed = json.dumps(result, sort_keys=True) != json.dumps(snap["data"], sort_keys=True)
        except (TypeError, ValueError):
            changed = True
        if changed:
            snap["rev"] = int(snap.get("rev", 0)) + 1
        snap.update({"data": result, "ts": time.monotonic(), "busy": False})


def _versions_snapshot_rev():
    with _VERSIONS_SNAPSHOT_LOCK:
        return int(_VERSIONS_SNAPSHOT.get("rev", 0))


def _etag_matches(header_value, etag):
    """RFC 7232 If-None-Match: список тегов, W/-префикс слабости, сравнение без кавычек."""
    if not header_value:
        return False
    def norm(tag):
        tag = tag.strip()
        if tag.startswith("W/"):
            tag = tag[2:]
        return tag.strip('"')
    return norm(etag) in {norm(candidate) for candidate in header_value.split(",")}
_MERGED_PR_CACHE = {"ts": 0.0, "data": None}
_MERGED_PR_MIN_INTERVAL = 30.0
_REPO_SLUG = _ALLOWED_REMOTE_PATH.lstrip("/").removesuffix(".git")
_JOURNAL_DIR = os.path.join(BASE, "data", "updater")
_JOURNAL_PATH = os.path.join(_JOURNAL_DIR, "journal.json")
_SETTINGS_PATH = os.path.join(_JOURNAL_DIR, "settings.json")
_SETTINGS_DEFAULTS = {"merged_pr_cache_sec": 30.0}
_SETTINGS_BOUNDS = {"merged_pr_cache_sec": (5.0, 600.0)}
_TIMEOUT = 180
_BACKUP_TIMEOUT = 600
_PARK_THRESHOLD = 32 * 1024 * 1024
_JOURNAL_STATES = {"IDLE", "CHECKED", "APPLYING", "CODE_UPDATED", "RESTORING", "PREPARING", "RESTART_REQUIRED", "COMPLETED", "FAILED", "RECOVERY_REQUIRED", "UPDATE_NEEDS_REPAIR"}
_TERMINAL_STATES = {"IDLE", "COMPLETED", "FAILED"}


class UpdateError(RuntimeError):
    def __init__(self, message, code="update_error", status=409, details=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.details = details or {}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _run_git(args, timeout=30):
    """Запуск только сформированных внутри модуля Git-команд; shell всегда выключен."""
    argv = ["git", "-C", BASE] + [str(item) for item in args]
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "Never"
    env["GIT_ALLOW_PROTOCOL"] = "https"
    argv[3:3] = ["-c", "protocol.ext.allow=never", "-c", "protocol.file.allow=never"]
    try:
        proc = subprocess.run(
            argv, cwd=BASE, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, shell=False, env=env,
        )
    except subprocess.TimeoutExpired:
        raise UpdateError("Git operation timed out", "git_timeout", 504)
    except OSError as exc:
        raise UpdateError("Cannot start Git: %s" % exc, "git_unavailable", 503)
    return {
        "ok": proc.returncode == 0,
        "code": proc.returncode,
        "stdout": proc.stdout or "",
        "stderr": proc.stderr or "",
    }


def _git_ok(args, timeout=30):
    result = _run_git(args, timeout)
    if not result["ok"]:
        detail = (result["stderr"] or result["stdout"]).strip()
        raise UpdateError(detail[:3000] or "Git command failed", "git_failed", 409)
    return result["stdout"].rstrip("\r\n")


def _conflict_files_from_merge_tree(stdout):
    files = []
    for line in (stdout or "").splitlines():
        line = line.strip()
        if line.startswith("CONFLICT") and " in " in line:
            name = line.rsplit(" in ", 1)[1].strip()
            if name and name not in files:
                files.append(name)
    return files


def _parse_conflict_hunks(text):
    """Разбирает conflict markers (<<<<<<< / ======= / >>>>>>>) в hunks:
    [{"id": int, "ours": [lines], "theirs": [lines]}]. Чистая функция."""
    hunks = []
    lines = (text or "").splitlines()
    i = 0
    while i < len(lines):
        if lines[i].startswith("<<<<<<<"):
            ours = []
            j = i + 1
            while j < len(lines) and not lines[j].startswith("======="):
                ours.append(lines[j])
                j += 1
            theirs = []
            j += 1
            while j < len(lines) and not lines[j].startswith(">>>>>>>"):
                theirs.append(lines[j])
                j += 1
            hunks.append({"id": len(hunks), "ours": ours, "theirs": theirs})
            i = j + 1
        else:
            i += 1
    return hunks


def _apply_hunk_resolutions(text, resolutions):
    """resolutions: {hunk_id: {"choice": ours|theirs|both, "text": str}}.
    Возвращает текст файла с применёнными резолюциями (маркеры убраны). Чистая функция."""
    res = {int(k): v for k, v in (resolutions or {}).items()}
    lines = (text or "").splitlines()
    out = []
    i = 0
    hid = 0
    while i < len(lines):
        if lines[i].startswith("<<<<<<<"):
            j = i + 1
            while j < len(lines) and not lines[j].startswith("======="):
                j += 1
            j += 1
            while j < len(lines) and not lines[j].startswith(">>>>>>>"):
                j += 1
            r = res.get(hid) or {}
            choice = r.get("choice")
            if choice == "ours":
                out.extend(_hunk_side(lines, i, "ours"))
            elif choice == "theirs":
                out.extend(_hunk_side(lines, i, "theirs"))
            elif choice == "both":
                out.extend(str(r.get("text") or "").splitlines())
            else:
                raise UpdateError("Hunk %d не разрешён (нет choice)." % hid, "unresolved_hunks", 409)
            hid += 1
            i = j + 1
        else:
            out.append(lines[i])
            i += 1
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def _hunk_side(lines, start, side):
    """Строки одной стороны hunk, начинающегося в lines[start] ('<<<<<<<')."""
    j = start + 1
    while j < len(lines) and not lines[j].startswith("======="):
        j += 1
    if side == "ours":
        return list(lines[start + 1:j])
    j += 1
    end = j
    while end < len(lines) and not lines[end].startswith(">>>>>>>"):
        end += 1
    return list(lines[j:end])


def _rebase_pr_onto_main(remote, number, head_ref):
    """Best-effort: rebase PR head branch onto fresh main in a temp worktree and push back to the PR branch.
    Never touches the user's checkout. Returns True only if the remote PR branch was actually updated."""
    import tempfile
    tmp = None
    try:
        _git_ok(["fetch", "--no-tags", remote, "main", "pull/%d/head" % number], timeout=90)
        main_ref = "refs/remotes/%s/main" % remote
        _git_ok(["rev-parse", "--verify", main_ref], timeout=10)
        tmp = tempfile.mkdtemp(prefix="drmaicu-pr-rebase-")
        _git_ok(["worktree", "add", "--detach", tmp, "FETCH_HEAD"], timeout=60)
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"}
        rb = subprocess.run(["git", "-C", tmp, "rebase", main_ref], capture_output=True, text=True, timeout=300, shell=False, env=env)
        if rb.returncode != 0:
            subprocess.run(["git", "-C", tmp, "rebase", "--abort"], capture_output=True, timeout=60, shell=False, env=env)
            return False
        head_sha = subprocess.run(["git", "-C", tmp, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=30, shell=False, env=env).stdout.strip()
        old_sha = _git_ok(["rev-parse", "FETCH_HEAD"], timeout=10)
        if head_sha == old_sha:
            return False  # rebase — no-op, ветка и так без конфликтов
        push = subprocess.run(["git", "-C", tmp, "push", remote, "HEAD:%s" % head_ref], capture_output=True, text=True, timeout=120, shell=False, env=env)
        return push.returncode == 0
    except Exception:
        return False
    finally:
        if tmp:
            try:
                _git_ok(["worktree", "remove", "--force", tmp], timeout=30)
            except Exception:
                pass


def _rerun_failed_ci_runs(branch):
    """Rerun failed CI workflow runs on the PR head branch (gh run rerun --failed). Local repo untouched.
    Returns (rerun_count, runs_found)."""
    runs_raw = _gh_run(["run", "list", "--repo", _REPO_SLUG, "--branch", branch, "--limit", "10",
                        "--json", "databaseId,status,conclusion,event,name"], timeout=20)
    runs = []
    if runs_raw:
        try:
            runs = json.loads(runs_raw)
        except ValueError:
            runs = []
    bad = {"failure", "cancelled", "timed_out", "action_required", "stale", "startup_failure"}
    targets = [r for r in runs if str(r.get("conclusion") or "").lower() in bad]
    rerun = 0
    for r in targets[:5]:
        rid = r.get("databaseId")
        if not rid:
            continue
        if _gh_run(["run", "rerun", str(rid), "--repo", _REPO_SLUG, "--failed"], timeout=30) is not None:
            rerun += 1
    return rerun, len(runs)


def _pr_conflict_map(remote, number):
    """В temp worktree мержит PR head в свежий origin/main и возвращает
    (head_sha, base_sha, {path: conflicted text}) для неразрешимых файлов.
    Рабочее дерево пользователя не трогается. Never raises UpdateError git_failed — падает наружу."""
    import tempfile
    tmp = None
    try:
        _git_ok(["fetch", "--no-tags", remote, "main", "pull/%d/head" % number], timeout=90)
        base = _git_ok(["rev-parse", "--verify", "refs/remotes/%s/main" % remote], timeout=10)
        head = _git_ok(["rev-parse", "FETCH_HEAD"], timeout=10)
        tmp = tempfile.mkdtemp(prefix="drmaicu-pr-conflicts-")
        _git_ok(["worktree", "add", "--detach", tmp, "refs/remotes/%s/main" % remote], timeout=60)
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"}
        subprocess.run(["git", "-C", tmp, "merge", "--no-commit", "--no-ff", "FETCH_HEAD"],
                       capture_output=True, text=True, timeout=300, shell=False, env=env)
        unmerged = subprocess.run(["git", "-C", tmp, "diff", "--name-only", "--diff-filter=U"],
                                  capture_output=True, text=True, timeout=30, shell=False, env=env).stdout.split()
        files = {}
        for path in unmerged:
            with open(os.path.join(tmp, path), encoding="utf-8", errors="replace") as f:
                files[path] = f.read()
        subprocess.run(["git", "-C", tmp, "merge", "--abort"], capture_output=True, timeout=30, shell=False, env=env)
        return head, base, files
    finally:
        if tmp:
            try:
                _git_ok(["worktree", "remove", "--force", tmp], timeout=30)
            except Exception:
                pass


def _resolve_pr_in_worktree(remote, number, head_ref, expected_sha, files, res_map, message):
    """В temp worktree: merge PR head в origin/main, применяет res_map {path: {hunk_id: choice/text}},
    commit и push --force-with-lease=<head_ref>:<expected_sha> в ветку PR. Возвращает новый head sha."""
    import tempfile
    tmp = None
    try:
        _git_ok(["fetch", "--no-tags", remote, "main", "pull/%d/head" % number], timeout=90)
        tmp = tempfile.mkdtemp(prefix="drmaicu-pr-resolve-")
        _git_ok(["worktree", "add", "--detach", tmp, "refs/remotes/%s/main" % remote], timeout=60)
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"}
        subprocess.run(["git", "-C", tmp, "merge", "--no-commit", "--no-ff", "FETCH_HEAD"],
                       capture_output=True, text=True, timeout=300, shell=False, env=env)
        for path, hunks in res_map.items():
            full = os.path.join(tmp, path)
            with open(full, encoding="utf-8", errors="replace") as f:
                text = f.read()
            new_text = _apply_hunk_resolutions(text, hunks)
            with open(full, "w", encoding="utf-8", newline="") as f:
                f.write(new_text)
            if path.endswith(".py"):
                compile(new_text, path, "exec")  # синтаксис до commit; фронтенд валидирует CI
            _git_ok(["-C", tmp, "add", "--", path], timeout=30)
        _git_ok(["-C", tmp, "commit", "-m", message], timeout=60)
        new_head = _git_ok(["-C", tmp, "rev-parse", "HEAD"], timeout=10)
        push = subprocess.run(
            ["git", "-C", tmp, "push", "--force-with-lease=%s:%s" % (head_ref, expected_sha), remote, "HEAD:%s" % head_ref],
            capture_output=True, text=True, timeout=120, shell=False, env=env)
        if push.returncode != 0:
            raise UpdateError("Push в ветку PR #%d отклонён (lease/protection): %s" % (number, (push.stderr or "").strip()[:300]), "push_rejected", 409)
        return new_head
    finally:
        if tmp:
            try:
                _git_ok(["worktree", "remove", "--force", tmp], timeout=30)
            except Exception:
                pass


def _read_journal():
    try:
        with open(_JOURNAL_PATH, "r", encoding="utf-8") as stream:
            data = json.load(stream)
        if not isinstance(data, dict) or data.get("schema") != 1:
            raise ValueError("unknown journal schema")
        if data.get("state") not in _JOURNAL_STATES:
            raise ValueError("unknown journal state")
        if data.get("state") != "IDLE" and not re.fullmatch(r"[0-9a-f]{32}", str(data.get("id", ""))):
            raise ValueError("invalid operation id")
        for key in ("old_head", "remote_head", "new_head", "backup_oid"):
            if data.get(key) is not None and not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", str(data[key])):
                raise ValueError("invalid " + key)
        if data.get("backup_ref") and data["backup_ref"] != "refs/drmaicu/update-backups/" + data["id"]:
            raise ValueError("invalid backup ref")
        return data
    except FileNotFoundError:
        return {"schema": 1, "state": "IDLE", "updated_at": _now()}
    except Exception as exc:
        raise UpdateError(
            "Журнал обновления повреждён; автоматическое продолжение запрещено: %s" % exc,
            "journal_corrupt", 423,
        )


def _peek_state(path):
    try:
        with open(path, "r", encoding="utf-8") as stream:
            data = json.load(stream)
        if isinstance(data, dict) and data.get("state") in _JOURNAL_STATES:
            return data.get("state")
    except (OSError, ValueError):
        pass
    return None


def _orphan_tmp_state():
    # R-162 (UPD-07): committed journal.json — авторитетный state; если его нет — state из самого orphan tmp (in-flight запись); иначе IDLE.
    return _peek_state(_JOURNAL_PATH) or _peek_state(_JOURNAL_PATH + ".tmp") or "IDLE"


def _remove_orphan_tmp(tmp_path, state):
    # R-162 (UPD-07): при терминальном state orphan tmp безопасно удалить; фиксируем событие в journal + метрику core.obs.
    try:
        os.remove(tmp_path)
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise UpdateError(
            "Не удалось удалить незавершённый временный журнал обновления; требуется ручная проверка.",
            "journal_temp_orphan", 423,
        ) from exc
    try:
        from core import obs as _obs
        _obs.emit("updater.orphan_tmp_removed", "orphan journal.json.tmp auto-removed at terminal state %s" % state, level="warn", state=state)
        _obs.inc("updater.orphan_tmp_removed")
    except Exception:
        pass
    try:
        journal = _read_journal()
        events = journal.setdefault("events", [])
        events.append({"at": _now(), "event": "orphan_tmp_removed", "state": state})
        journal["events"] = events[-200:]
        _save_journal(journal)
    except Exception:
        pass


def _load_journal(auto_clean_orphan_tmp=True):
    tmp_path = _JOURNAL_PATH + ".tmp"
    if os.path.exists(tmp_path):
        orphan_state = _orphan_tmp_state()
        if auto_clean_orphan_tmp and orphan_state in _TERMINAL_STATES:
            _remove_orphan_tmp(tmp_path, orphan_state)
        else:
            raise UpdateError(
                "Обнаружен незавершённый временный журнал обновления. Файл сохранён для диагностики; продолжение возможно после ручной проверки.",
                "journal_temp_orphan", 423,
            )
    return _read_journal()


@contextmanager
def _process_lock():
    """OS-owned lock; released automatically on process exit. Never unlink lock file."""
    os.makedirs(_JOURNAL_DIR, exist_ok=True)
    path = os.path.join(_JOURNAL_DIR, "operation.lock")
    with open(path, "a+b") as stream:
        if os.fstat(stream.fileno()).st_size == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise UpdateError("Другая операция обновления или блокировка файла. Путь исправления: завершите другую операцию и повторите запрос.", "update_locked", 423) from exc
        # Stamp the holder (pid) so the panel can show which agent/process owns the update lock.
        holder_path = os.path.join(_JOURNAL_DIR, "operation.lock.holder")
        holder_tmp = holder_path + ".tmp"
        with open(holder_tmp, "w", encoding="utf-8", newline="\n") as holder:
            holder.write(json.dumps({"pid": os.getpid(), "acquired_at": _now()}, ensure_ascii=False))
            holder.flush()
            os.fsync(holder.fileno())
        os.replace(holder_tmp, holder_path)
        _PROCESS_LOCK_HELD["held"] = True
        try:
            yield
        finally:
            _PROCESS_LOCK_HELD["held"] = False
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _read_lock_holder_file():
    holder_path = os.path.join(_JOURNAL_DIR, "operation.lock.holder")
    try:
        with open(holder_path, "r", encoding="utf-8") as holder:
            data = json.load(holder)
    except (OSError, ValueError):
        return None
    pid = data.get("pid") if isinstance(data, dict) else None
    if not isinstance(pid, int) or isinstance(pid, bool):
        return None
    return {"pid": pid, "acquired_at": data.get("acquired_at")}


def _lock_holder():
    """Read-only: which process currently holds the update operation lock, or None."""
    holder = _read_lock_holder_file()
    if holder and holder["pid"] == os.getpid() and _PROCESS_LOCK_HELD["held"]:
        # Same process (e.g. Windows re-lock quirk): we know we hold the lock.
        return holder
    lock_path = os.path.join(_JOURNAL_DIR, "operation.lock")
    try:
        stream = open(lock_path, "a+b")
    except OSError:
        return None
    try:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                return None
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            return None
        except (OSError, ImportError):
            pass
    finally:
        stream.close()
    return holder


def _replace_journal(temp, destination):
    _upd_history.replace_journal(temp, destination)


def _save_journal(data):
    os.makedirs(_JOURNAL_DIR, exist_ok=True)
    data["updated_at"] = _now()
    # Keep a bounded structured audit trail, not arbitrary subprocess output/secrets.
    if data.get("id"):
        events = data.setdefault("events", [])
        event = {"at": data["updated_at"], "state": data.get("state"), "step": data.get("active_step")}
        if data.get("error_code"):
            event["code"] = data["error_code"]
        if not events or any(events[-1].get(k) != event.get(k) for k in ("state", "step", "code")):
            events.append(event)
            data["events"] = events[-200:]
    temp = _JOURNAL_PATH + ".tmp"
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    with open(temp, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    _replace_journal(temp, _JOURNAL_PATH)


def _archive_terminal(journal):
    _upd_history.archive_terminal(journal, _JOURNAL_DIR, version_or_none=_version_or_none)


def _history():
    return _upd_history.load_history(_JOURNAL_DIR)


_version_tuple = _upd_history.version_tuple


def _unpushed_commits():
    """Local-only (no network): commits ahead of origin/<branch>; None on any error."""
    try:
        branch, _upstream, remote, remote_branch = _branch_and_upstream()
        _validate_official_remote(remote)
        track = "refs/remotes/%s/%s" % (remote, remote_branch)
        count = int(_git_ok(["rev-list", "--count", "%s..HEAD" % track], timeout=10))
        commits = []
        if count > 0:
            out = _git_ok(["rev-list", "--format=%H%x1f%s", "%s..HEAD" % track, "-n", "20"], timeout=10)
            for line in out.splitlines():
                sha, sep, subject = line.partition("\x1f")
                if sep and re.fullmatch(r"[0-9a-f]{40,64}", sha or ""):
                    commits.append({"sha": sha, "subject": subject})
        return {"branch": branch, "track": track, "count": count, "commits": commits}
    except Exception:
        return None


def _behind_commits():
    """Local-only (no network): commits on origin/<branch> that are NOT in local HEAD
    (remote ahead of installed HEAD); None on any error. Complements _unpushed_commits:
    unpushed = track..HEAD, behind = HEAD..track."""
    try:
        branch, _upstream, remote, remote_branch = _branch_and_upstream()
        _validate_official_remote(remote)
        track = "refs/remotes/%s/%s" % (remote, remote_branch)
        count = int(_git_ok(["rev-list", "--count", "HEAD..%s" % track], timeout=10))
        commits = []
        if count > 0:
            out = _git_ok(["rev-list", "--format=%H%x1f%s", "HEAD..%s" % track, "-n", "20"], timeout=10)
            for line in out.splitlines():
                sha, sep, subject = line.partition("\x1f")
                if sep and re.fullmatch(r"[0-9a-f]{40,64}", sha or ""):
                    commits.append({"sha": sha, "subject": subject})
        return {"branch": branch, "track": track, "count": count, "commits": commits}
    except Exception:
        return None


def _gh_run(args, timeout=20):
    gh = shutil.which("gh")
    if not gh:
        return None
    env = os.environ.copy()
    env["GH_PROMPT_DISABLED"] = "1"
    try:
        proc = subprocess.run(
            [gh] + [str(item) for item in args], cwd=BASE, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, shell=False, env=env,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout or ""


def _http_json(url, timeout=12):
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "drmAIcu-local-updater",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


_GH_TOKEN_CACHE = {"value": None, "ts": 0.0}
_GH_TOKEN_TTL = 600.0
_GITHUB_ETAGS = {}  # remote_branch -> ETag последнего 200-ответа


def _github_token():
    """Токен для REST-пробника из 'gh auth token' (кэш 10 мин); None -> анонимный режим.
    Значение никогда не логируется."""
    now = time.monotonic()
    if _GH_TOKEN_CACHE["value"] is not None and (now - _GH_TOKEN_CACHE["ts"]) < _GH_TOKEN_TTL:
        return _GH_TOKEN_CACHE["value"]
    raw = _gh_run(["auth", "token"])
    token = raw.strip() if raw and raw.strip() else None
    _GH_TOKEN_CACHE.update({"value": token, "ts": now})
    return token


def _github_head_sha(remote_branch):
    """Conditional REST probe ветки: If-None-Match/ETag, 304 не расходует rate limit GitHub.
    'unchanged' -> HEAD не двигался; sha -> сдвинулся; None -> пробник недоступен
    (нет сети/лимит исчерпан) — вызывающий уходит в ls-remote (git-протокол, вне лимитов)."""
    url = "https://api.github.com/repos/%s/commits/%s" % (_REPO_SLUG, remote_branch)
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "drmAIcu-local-updater",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    etag = _GITHUB_ETAGS.get(remote_branch)
    if etag:
        headers["If-None-Match"] = etag
    token = _github_token()
    if token:
        headers["Authorization"] = "Bearer %s" % token
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            new_etag = response.headers.get("ETag")
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return "unchanged"
        return None
    except (OSError, ValueError):
        return None
    if new_etag:
        _GITHUB_ETAGS[remote_branch] = new_etag
    sha = payload.get("sha") if isinstance(payload, dict) else None
    return sha if isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{40,64}", sha) else None


_BUCKET_ALIASES = {
    "success": "success", "pass": "success",
    "failure": "failure", "fail": "failure",
    "neutral": "neutral", "skipping": "neutral", "skipped": "neutral", "cancelled": "neutral",
    "pending": "pending", "in_progress": "pending", "queued": "pending",
}


def _normalize_bucket(bucket):
    # gh CLI новых версий отдаёт pass/fail/skipping, старый/API — success/failure/neutral
    return _BUCKET_ALIASES.get(str(bucket or "pending").lower(), "pending")


def _pr_status_from_checks(checks):
    if not checks:
        return "none"
    buckets = {_normalize_bucket(bucket) for _name, bucket in checks}
    if buckets <= {"success", "neutral"}:
        return "green"
    if "failure" in buckets:
        return "red"
    return "pending"


def _pr_areas(paths):
    """Области влияния PR по изменённым файлам: backend/frontend/design/updater/docs."""
    areas = set()
    for raw in paths:
        p = str(raw or "").replace("\\", "/").lower()
        if p.endswith(".py"):
            areas.add("backend")
        if p.startswith("src/") or p.startswith("dist/") or p in ("package.json", "package-lock.json"):
            areas.add("frontend")
        if p.startswith("src/components/layout/") or p in ("src/i18n.ts", "src/utils/layout.ts"):
            areas.add("design")
        if p.startswith("core/updater/") or p == "api/routes_updates.py":
            areas.add("updater")
        if p.startswith("docs/") or p == "readme.md":
            areas.add("docs")
        if p.startswith("studio/") or p.startswith(".github/"):
            areas.add("studio")
    return sorted(areas)


def _pr_entry(number, title, head, url, sha, checks, created_at=None, updated_at=None, areas=None, draft=False):
    return {
        "number": number,
        "title": str(title or "")[:200],
        "head": str(head or ""),
        "url": str(url or ""),
        "sha": sha if isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{40,64}", sha) else None,
        "checks": _pr_status_from_checks(checks),
        "checks_list": [{"name": name, "bucket": bucket} for name, bucket in checks[:20]],
        "created_at": created_at,
        "updated_at": updated_at,
        "areas": areas or [],
        "draft": bool(draft),
    }


def _fetch_pr_checks(number):
    checks = []
    # gh pr checks не поддерживает --limit (unknown flag -> exit != 0 -> тихий None); без него команда валидна
    checks_raw = _gh_run(["pr", "checks", str(number), "--repo", _REPO_SLUG, "--json", "name,bucket"])
    if checks_raw is not None:
        try:
            for chk in json.loads(checks_raw):
                checks.append((str(chk.get("name") or "check"), _normalize_bucket(chk.get("bucket"))))
        except ValueError:
            checks = []
    if not checks:
        # fallback: statusCheckRollup (шардированный CI даёт много check-runs; gh pr checks может не отдать все)
        view_raw = _gh_run(["pr", "view", str(number), "--repo", _REPO_SLUG, "--json", "statusCheckRollup"])
        if view_raw is not None:
            try:
                rollup = (json.loads(view_raw) or {}).get("statusCheckRollup") or []
                for cr in rollup:
                    if not isinstance(cr, dict):
                        continue
                    status = str(cr.get("status") or "").lower()
                    conclusion = str(cr.get("conclusion") or "").lower()
                    if status != "completed":
                        bucket = "pending"
                    elif conclusion == "success":
                        bucket = "success"
                    elif conclusion in ("skipped", "neutral"):
                        bucket = "neutral"
                    elif conclusion == "failure":
                        bucket = "failure"
                    else:
                        bucket = "pending"
                    checks.append((str(cr.get("name") or "check"), bucket))
            except ValueError:
                checks = []
    return checks


def _cached_checks(sha, number):
    """CI-статус привязан к head SHA: завершённые проверки иммутабельны (re-run перекрывается TTL),
    pending — короткий TTL. Экономит gh pr checks x N при каждом обновлении кэша PR."""
    now = time.monotonic()
    with _PR_LOCK:
        hit = _CHECKS_CACHE.get(sha)
        if hit is not None:
            ttl = _CHECKS_PENDING_TTL if hit["pending"] else _CHECKS_DONE_TTL
            if (now - hit["ts"]) < ttl:
                return hit["checks"]
    checks = _fetch_pr_checks(number)
    with _PR_LOCK:
        _CHECKS_CACHE[sha] = {"checks": checks, "ts": now, "pending": _pr_status_from_checks(checks) == "pending"}
    return checks


def _invalidate_checks_cache():
    with _PR_LOCK:
        _CHECKS_CACHE.clear()


def _prs_via_gh():
    # createdAt/updatedAt/files запрашиваются здесь же, одним вызовом: отдельный
    # "gh pr view" на каждый PR давал N+1 subprocess'ов и лавину latency при пачке PR.
    raw = _gh_run(["pr", "list", "--repo", _REPO_SLUG, "--state", "open", "--limit", "30",
                   "--json", "number,title,headRefName,url,headRefOid,isDraft,createdAt,updatedAt,files"])
    if raw is None:
        return None
    try:
        items = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(items, list):
        return None
    result = []
    for item in items:
        try:
            number = int(item.get("number"))
        except (TypeError, ValueError):
            continue
        sha_key = item.get("headRefOid")
        sha_key = sha_key if isinstance(sha_key, str) and sha_key else "pr-%d" % number
        checks = _cached_checks(sha_key, number)
        created_at = item.get("createdAt") if isinstance(item.get("createdAt"), str) else None
        updated_at = item.get("updatedAt") if isinstance(item.get("updatedAt"), str) else None
        files = item.get("files")
        if created_at is None or updated_at is None or not isinstance(files, list):
            # fallback для старых gh, не отдающих эти поля в pr list
            view_raw = _gh_run(["pr", "view", str(number), "--repo", _REPO_SLUG, "--json", "createdAt,updatedAt,files"])
            if view_raw is not None:
                try:
                    view = json.loads(view_raw)
                    created_at = created_at or view.get("createdAt")
                    updated_at = updated_at or view.get("updatedAt")
                    files = view.get("files")
                except ValueError:
                    files = files if isinstance(files, list) else []
        paths = []
        if isinstance(files, list):
            paths = [f.get("path") for f in files if isinstance(f, dict)]
        result.append(_pr_entry(number, item.get("title"), item.get("headRefName"),
                                item.get("url"), item.get("headRefOid"), checks,
                                created_at, updated_at, _pr_areas(paths), item.get("isDraft")))
    return result


def _prs_via_api():
    base = "https://api.github.com/repos/%s" % _REPO_SLUG
    pulls = _http_json(base + "/pulls?state=open&per_page=30")
    if not isinstance(pulls, list):
        return None
    result = []
    for pull in pulls:
        try:
            number = int(pull.get("number"))
        except (TypeError, ValueError):
            continue
        head = pull.get("head") or {}
        sha = head.get("sha")
        checks = []
        if isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{40,64}", sha):
            try:
                runs = _http_json(base + "/commits/%s/check-runs?per_page=100" % sha)
                for run in runs.get("check_runs", []):
                    status = str(run.get("status") or "")
                    conclusion = str(run.get("conclusion") or "").lower()
                    if status != "completed":
                        bucket = "pending"
                    elif conclusion == "success":
                        bucket = "success"
                    elif conclusion in ("skipped", "neutral"):
                        bucket = "neutral"
                    elif conclusion in ("failure", "timed_out", "cancelled", "action_required"):
                        bucket = "failure"
                    else:
                        bucket = "pending"
                    checks.append((str(run.get("name") or "check"), bucket))
            except Exception:
                checks = []
        paths = []
        try:
            files = _http_json(base + "/pulls/%d/files?per_page=100" % number)
            if isinstance(files, list):
                paths = [f.get("filename") for f in files if isinstance(f, dict)]
        except Exception:
            paths = []
        result.append(_pr_entry(number, pull.get("title"), head.get("ref"),
                                pull.get("html_url"), sha, checks,
                                pull.get("created_at"), pull.get("updated_at"), _pr_areas(paths),
                                pull.get("draft")))
    return result


_BRANCHES_CACHE = {"ts": 0.0, "data": None}
_BRANCHES_MIN_INTERVAL = 30.0


def _branches(limit=25):
    """Remote branches (кроме main) со счётом коммитов вне origin/main и привязкой к PR.

    Показывает «отвязавшиеся» ветки: коммиты запушены, PR смержен или закрыт — ветка осталась.
    Read-only, throttled-кэш 30с (как _merged_prs), never raises -> [] при любой ошибке.
    """
    now = time.monotonic()
    with _PR_LOCK:
        cached = _BRANCHES_CACHE["data"]
        if cached is not None and (now - _BRANCHES_CACHE["ts"]) < _BRANCHES_MIN_INTERVAL:
            return cached
    try:
        out = _git_ok(["for-each-ref", "--format=%(refname:short)", "refs/remotes/origin"], timeout=10)
        names = []
        for line in out.splitlines():
            name = line.strip()
            if name.startswith("origin/") and name not in ("origin/main", "origin/HEAD"):
                names.append(name[len("origin/"):])
        open_prs = _open_prs()
        merged = _merged_prs(limit=50)
        rows = []
        for branch in names[:limit]:
            ref = "refs/remotes/origin/" + branch
            try:
                tip = _git_ok(["rev-parse", "--verify", ref], timeout=10).strip()
            except Exception:
                continue
            try:
                ahead = int(_git_ok(["rev-list", "--count", "refs/remotes/origin/main..%s" % ref], timeout=10).strip() or "0")
            except Exception:
                ahead = 0
            pr = next((p for p in open_prs if p.get("ref") == branch), None)
            merged_pr = next((m for m in merged if m.get("sha") and m.get("sha") == tip), None)
            if pr is not None:
                status = "draft" if pr.get("draft") else "open"
                pr_number, pr_title = pr.get("number"), pr.get("title")
            elif merged_pr is not None:
                status = "merged"
                pr_number, pr_title = merged_pr.get("number"), merged_pr.get("subject")
            else:
                status = "none"
                pr_number, pr_title = None, None
            rows.append({
                "branch": branch,
                "ahead": ahead,
                "pr": pr_number,
                "pr_title": pr_title,
                "status": status,
            })
        rows.sort(key=lambda r: (r["status"] != "none", -(r["ahead"] or 0), r["branch"]))
        with _PR_LOCK:
            _BRANCHES_CACHE["data"] = rows
            _BRANCHES_CACHE["ts"] = now
        return rows
    except Exception:
        with _PR_LOCK:
            _BRANCHES_CACHE["data"] = []
            _BRANCHES_CACHE["ts"] = now
        return []


def _list_open_prs():
    """(prs|None). Записывает последнюю ошибку выборки в _PR_FETCH_ERROR, чтобы панель
    показывала, почему open_prs пуст, вместо молчаливого [] при сбое gh/API."""
    try:
        data = _prs_via_gh()
        if data is not None:
            _PR_FETCH_ERROR["msg"] = None
            _PR_FETCH_ERROR["source"] = "gh"
            return data
        api = _prs_via_api()
        if api is not None:
            _PR_FETCH_ERROR["msg"] = None
            _PR_FETCH_ERROR["source"] = "api"
            return api
        _PR_FETCH_ERROR["msg"] = "gh: no data (gh missing/failed); api: unexpected response"
        _PR_FETCH_ERROR["source"] = None
        return None
    except Exception as exc:
        _PR_FETCH_ERROR["msg"] = "%s: %s" % (type(exc).__name__, exc)
        _PR_FETCH_ERROR["source"] = None
        return None


def _open_prs(force=False):
    """Throttled, busy-guarded cache of open PRs with CI status; never raises, [] on failure."""
    now = time.monotonic()
    with _PR_LOCK:
        if _PR_CACHE["busy"]:
            return _PR_CACHE["data"] or []
        if not force and _PR_CACHE["data"] is not None and (now - _PR_CACHE["ts"]) < _PR_MIN_INTERVAL:
            return _PR_CACHE["data"]
        _PR_CACHE["busy"] = True
    try:
        data = _list_open_prs()
        with _PR_LOCK:
            _PR_CACHE["ts"] = time.monotonic()
            _PR_CACHE["data"] = data if data is not None else []
            _PR_CACHE["error"] = None if data is not None else _PR_FETCH_ERROR.get("msg")
            _PR_CACHE["source"] = _PR_FETCH_ERROR.get("source") if data is not None else None
            return _PR_CACHE["data"]
    finally:
        with _PR_LOCK:
            _PR_CACHE["busy"] = False


def _open_prs_meta():
    """Диагностика кэша PR для /api/updates/versions: последняя ошибка, источник, возраст. Never raises."""
    with _PR_LOCK:
        ts = _PR_CACHE.get("ts") or 0.0
        data = _PR_CACHE.get("data")
        return {
            "error": _PR_CACHE.get("error"),
            "source": _PR_CACHE.get("source"),
            "age_sec": round(time.monotonic() - ts, 1) if ts and data is not None else None,
        }


def _load_settings():
    """Read-only: data/updater/settings.json merged over defaults. Never raises."""
    out = dict(_SETTINGS_DEFAULTS)
    try:
        with open(_SETTINGS_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for key in _SETTINGS_DEFAULTS:
                if key in data:
                    out[key] = data[key]
    except Exception:
        pass
    return out


def _merged_pr_min_interval():
    """Cache TTL for _merged_prs, clamped to _SETTINGS_BOUNDS. Live-read from settings.json."""
    lo, hi = _SETTINGS_BOUNDS["merged_pr_cache_sec"]
    try:
        return max(lo, min(hi, float(_load_settings().get("merged_pr_cache_sec", _MERGED_PR_MIN_INTERVAL))))
    except (TypeError, ValueError):
        return _MERGED_PR_MIN_INTERVAL


def get_updater_settings():
    return _load_settings()


def set_updater_settings(updates):
    """Validate + atomically persist updater settings. Raises UpdateError on bad input."""
    if not isinstance(updates, dict):
        raise UpdateError("Некорректные настройки апдейтера.", "invalid_settings", 422)
    merged = _load_settings()
    for key, value in updates.items():
        if key not in _SETTINGS_DEFAULTS:
            raise UpdateError("Неизвестная настройка апдейтера: %s" % key, "invalid_settings", 422)
        lo, hi = _SETTINGS_BOUNDS[key]
        try:
            num = float(value)
        except (TypeError, ValueError):
            raise UpdateError("Настройка %s должна быть числом." % key, "invalid_settings", 422)
        if not (lo <= num <= hi):
            raise UpdateError("Настройка %s должна быть в диапазоне %g..%g." % (key, lo, hi), "invalid_settings", 422)
        merged[key] = num
    os.makedirs(_JOURNAL_DIR, exist_ok=True)
    tmp_path = _SETTINGS_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, _SETTINGS_PATH)
    return merged


def _merged_prs(limit=12):
    """Read-only: recent merge-commits on origin/main parsed as merged PRs (#N + subject).
    Each entry gets `applied` = merge-commit is an ancestor of local HEAD (i.e. really
    installed locally, not just on GitHub). Never raises (any failure -> []).
    Throttled cache for the default limit: the polled versions/overview path must stay fast,
    so we don't run merge-base per PR on every request (slow git on Windows/VPN => overview timeouts)."""
    if limit == 12:
        now = time.monotonic()
        cached = _MERGED_PR_CACHE["data"]
        if cached is not None and (now - _MERGED_PR_CACHE["ts"]) < _merged_pr_min_interval():
            return cached
    try:
        out = _git_ok(["log", "--merges", "--format=%H%x1f%cI%x1f%s", "-n", "40", "refs/remotes/origin/main"], timeout=10)
    except Exception:
        return []
    prs = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        sha, _, rest = line.partition("\x1f")
        commit_date, _, subject = rest.partition("\x1f")
        m = re.search(r"[Mm]erge (?:PR|pull request) #(\d+)", subject)
        if not m:
            continue
        applied = None
        try:
            _git_ok(["merge-base", "--is-ancestor", sha, "HEAD"], timeout=5)
            applied = True
        except Exception:
            applied = False
        prs.append({"number": int(m.group(1)), "sha": sha[:12], "subject": subject[:200], "applied": applied, "date": commit_date[:19] or None})
        if len(prs) >= limit:
            break
    if limit == 12:
        _MERGED_PR_CACHE["ts"] = time.monotonic()
        _MERGED_PR_CACHE["data"] = prs
    return prs


_LAST_PR_CACHE = {}
_LAST_PR_TTL = 15.0


def _last_pr_for_ref(ref):
    """Номер последнего PR, влитого в ref: merge-коммит 'Merge pull request #N' или
    squash-суффикс '(#N)' в title. None если в ref только ручные коммиты (rebase/direct push).
    Read-only, кэш по ref, never raises."""
    now = time.monotonic()
    hit = _LAST_PR_CACHE.get(ref)
    if hit is not None and (now - hit[0]) < _LAST_PR_TTL:
        return hit[1]
    value = None
    try:
        out = _git_ok(["log", "-n", "30", "--format=%s", ref], timeout=10)
        for line in out.splitlines():
            subject = line.strip()
            if not subject:
                continue
            m = re.search(r"[Mm]erge (?:PR|pull request) #(\d+)", subject)
            if not m:
                m = re.search(r"\(#(\d+)\)\s*$", subject)
            if m:
                value = int(m.group(1))
                break
    except Exception:
        value = None
    _LAST_PR_CACHE[ref] = (now, value)
    return value


def last_merged_pr(ref="HEAD"):
    """Public read-only: последний PR в ref (для /api/version); None при ручных коммитах."""
    return _last_pr_for_ref(ref)


def _dirty_count():
    """Local-only: uncommitted changes count (git status --porcelain); None on any error."""
    try:
        out = _git_ok(["status", "--porcelain"], timeout=10)
        return len([l for l in out.splitlines() if l.strip()])
    except Exception:
        return None


def _version_or_none(head):
    try:
        return _target_version(head)
    except UpdateError:
        return None


def _frontend_stale():
    """True, если dist/ собран раньше текущего HEAD (с tolerance 60 c, как во фронтенде)."""
    facts = _frontend_facts()
    if not facts.get("built") or not facts.get("updated_at"):
        return False
    head_date = _ref_commit_date("HEAD")
    if not head_date:
        return False
    try:
        fe_date = datetime.fromisoformat(facts["updated_at"])
        head = datetime.fromisoformat(head_date)
    except ValueError:
        return False
    return fe_date < head - timedelta(seconds=60)


def _ref_commit_date(ref):
    """ISO-8601 commit datetime of a ref (UTC), read-only; None when unavailable."""
    try:
        raw = _git_ok(["log", "-1", "--format=%cI", ref]).strip()
        datetime.fromisoformat(raw)
        return raw
    except Exception:
        return None


def _frontend_facts():
    """Фактическое состояние статического frontend (dist/): read-only, без сборки и без блокировки."""
    facts = {
        "built": False,
        "index_path": "dist/index.html",
        "fingerprint": None,
        "assets": 0,
        "updated_at": None,
    }
    try:
        index = os.path.join(BASE, "dist", "index.html")
        if not os.path.isfile(index):
            return facts
        digest = hashlib.sha256()
        with open(index, "rb") as stream:
            digest.update(stream.read())
        assets_dir = os.path.join(BASE, "dist", "assets")
        assets = 0
        if os.path.isdir(assets_dir):
            for name in sorted(os.listdir(assets_dir)):
                full = os.path.join(assets_dir, name)
                if os.path.isfile(full):
                    assets += 1
                    digest.update(name.encode("utf-8", errors="surrogatepass"))
                    digest.update(str(os.path.getsize(full)).encode("ascii"))
        facts.update({
            "built": True,
            "fingerprint": digest.hexdigest(),
            "assets": assets,
            "updated_at": datetime.fromtimestamp(os.path.getmtime(index), timezone.utc).isoformat(),
        })
    except OSError:
        return facts
    return facts


def _pid_alive(pid):
    """Best-effort liveness; never signals the process (Windows os.kill would terminate)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return None
    if os.name == "nt":
        return None
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None


def _patch_overview():
    """Единый источник обновлений и патчей (UPD-03): read-only сводка PATCHMASTER."""
    try:
        import patch_engine as _pe
        stats = _pe.stats()
        return {
            "available": True,
            "engine_version": stats.get("version"),
            "total": stats.get("total"),
            "applied": stats.get("applied"),
            "pending": stats.get("pending"),
            "errors": stats.get("errors"),
            "multi": stats.get("multi_count"),
            "locked": stats.get("locked"),
            "journal_pending": stats.get("journal_pending"),
            "journal_lock_reason": stats.get("journal_lock_reason") or None,
            "backups": stats.get("backups_count"),
        }
    except Exception:
        return {"available": False}


def _create_backup_bundle(operation_id, backup_ref, backup_oid):
    """Экспортирует backup ref в отдельный bundle вне .git и проверяет его."""
    backup_dir = os.path.join(_JOURNAL_DIR, "backups")
    os.makedirs(backup_dir, exist_ok=True)
    bundle_path = os.path.join(backup_dir, operation_id + ".bundle")
    _git_ok(["bundle", "create", bundle_path, backup_ref], _BACKUP_TIMEOUT)
    _git_ok(["bundle", "verify", bundle_path], _BACKUP_TIMEOUT)
    heads = _git_ok(["bundle", "list-heads", bundle_path], _BACKUP_TIMEOUT)
    if not any(line.split() == [backup_oid, backup_ref] for line in heads.splitlines()):
        raise UpdateError("Backup bundle не содержит ожидаемую Git-ссылку", "bundle_ref_missing")
    digest = hashlib.sha256()
    with open(bundle_path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return {
        "path": os.path.relpath(bundle_path, BASE).replace(os.sep, "/"),
        "sha256": digest.hexdigest(),
        "size_bytes": os.path.getsize(bundle_path),
    }

def _ensure_backup_ref(journal):
    """Проверяет ref; при потере Git-объекта восстанавливает его из проверенного bundle."""
    backup_ref = journal["backup_ref"]
    backup_oid = journal["backup_oid"]
    current_ref = _run_git(["rev-parse", "--verify", backup_ref])
    if current_ref.get("ok") and current_ref["stdout"].strip() != backup_oid:
        raise UpdateError("Backup ref указывает на неожиданный commit; автоматическая перезапись запрещена.", "backup_ref_mismatch", 423)
    object_exists = _run_git(["cat-file", "-e", backup_oid + "^{commit}"])
    if not object_exists["ok"]:
        bundle = journal.get("backup_bundle") or {}
        relative = bundle.get("path", "")
        expected_dir = os.path.realpath(os.path.join(_JOURNAL_DIR, "backups"))
        bundle_path = os.path.realpath(os.path.join(BASE, relative))
        if (not relative or os.path.commonpath([expected_dir, bundle_path]) != expected_dir
                or os.path.basename(bundle_path) != journal.get("id", "") + ".bundle"
                or not os.path.isfile(bundle_path)):
            raise UpdateError("Git backup object и внешний bundle недоступны.", "backup_missing", 423)
        digest = hashlib.sha256()
        with open(bundle_path, "rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != bundle.get("sha256"):
            raise UpdateError("Контрольная сумма внешнего backup bundle не совпала.", "backup_bundle_tampered", 423)
        _git_ok(["bundle", "verify", bundle_path], _TIMEOUT)
        heads = _git_ok(["bundle", "list-heads", bundle_path], _TIMEOUT)
        if not any(line.split() == [backup_oid, backup_ref] for line in heads.splitlines()):
            raise UpdateError("Backup bundle не содержит ожидаемый объект.", "backup_bundle_invalid", 423)
        _git_ok(["bundle", "unbundle", bundle_path], _TIMEOUT)
        object_exists = _run_git(["cat-file", "-e", backup_oid + "^{commit}"])
        if not object_exists["ok"]:
            raise UpdateError("Git не восстановил объект из backup bundle.", "backup_bundle_invalid", 423)
    if not current_ref.get("ok"):
        _git_ok(["update-ref", backup_ref, backup_oid])
    _git_ok(["cat-file", "-e", backup_ref + "^{commit}"])


def _repo_lock():
    # Локальный импорт предотвращает цикл api -> routes_updates -> updater -> api.shared.
    from plugins.repos import git_service
    return git_service.repo_operation_lock(BASE)


def _status():
    return _git_ok(["status", "--porcelain=v2", "--branch", "--untracked-files=all"])


def _worktree_status():
    return _git_ok(["status", "--porcelain=v1", "-z", "--untracked-files=all"])


def _status_fingerprint():
    """Отпечаток содержимого, а не только списка изменённых путей."""
    digest = hashlib.sha256()
    status = _worktree_status()
    staged_diff = _git_ok(["diff", "--cached", "--binary", "HEAD"])
    unstaged_diff = _git_ok(["diff", "--binary"])
    digest.update(status.encode("utf-8", errors="surrogatepass"))
    digest.update(staged_diff.encode("utf-8", errors="surrogatepass"))
    digest.update(unstaged_diff.encode("utf-8", errors="surrogatepass"))
    raw_paths = _git_ok(["ls-files", "--others", "--exclude-standard", "-z"])
    files = [item for item in raw_paths.split("\0") if item]
    root = os.path.realpath(BASE)
    for rel in sorted(files):
        if os.path.isabs(rel) or any(part in ("", ".", "..") for part in rel.replace("\\", "/").split("/")):
            raise UpdateError("Обнаружен небезопасный путь untracked-файла", "unsafe_untracked_path")
        full = os.path.join(root, rel)
        real = os.path.realpath(os.path.dirname(full))
        if os.path.commonpath([root, real]) != root:
            raise UpdateError("Untracked-файл выходит за пределы репозитория", "unsafe_untracked_path")
        info = os.lstat(full)
        digest.update(rel.encode("utf-8", errors="surrogatepass"))
        digest.update(("MODE:%s" % stat.S_IMODE(info.st_mode)).encode("ascii"))
        if stat.S_ISLNK(info.st_mode):
            digest.update(b"LINK")
            digest.update(os.readlink(full).encode("utf-8", errors="surrogatepass"))
        elif stat.S_ISREG(info.st_mode):
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(full, flags)
            try:
                opened = os.fstat(fd)
                if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                    raise UpdateError("Untracked-файл изменился во время проверки", "untracked_race")
                digest.update(b"FILE")
                while True:
                    chunk = os.read(fd, 1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
            finally:
                os.close(fd)
        else:
            digest.update(b"OTHER")
    return {"digest": digest.hexdigest()}


def _find_stash_oid(message):
    result = _run_git(["reflog", "show", "--format=%H%x1f%s", "refs/stash"])
    if not result["ok"]:
        return None
    for line in result["stdout"].splitlines():
        sha, separator, subject = line.partition("\x1f")
        if separator and message and (subject == message or subject.endswith(": " + message)) and re.fullmatch(r"[0-9a-f]{40,64}", sha):
            return sha
    return None


def _validate_repo_path(rel):
    if not isinstance(rel, str) or not rel.strip():
        raise UpdateError("Некорректный путь файла.", "invalid_path", 422)
    norm = rel.strip().replace("\\", "/")
    if os.path.isabs(rel) or norm.startswith("/") or any(part in ("", ".", "..") for part in norm.split("/")):
        raise UpdateError("Небезопасный путь: только относительный путь внутри репозитория.", "unsafe_path", 422)
    root = os.path.realpath(BASE)
    full = os.path.join(root, *norm.split("/"))
    try:
        real_parent = os.path.realpath(os.path.dirname(full))
        if os.path.commonpath([root, real_parent]) != root:
            raise UpdateError("Путь выходит за пределы репозитория.", "unsafe_path", 422)
    except ValueError:
        raise UpdateError("Путь выходит за пределы репозитория.", "unsafe_path", 422)
    return norm


def _stash_file_lists(backup_ref):
    """Списки путей из stash-коммита: (изменённые, удалённые, staged, untracked)."""
    changed, deleted = [], []
    tokens = _git_ok(["diff", "--name-status", "-z", backup_ref + "^", backup_ref]).split("\0")
    i = 0
    while i < len(tokens):
        status = tokens[i]
        if not status:
            i += 1
            continue
        path = tokens[i + 1] if i + 1 < len(tokens) else ""
        i += 3 if status[:1] in ("R", "C") else 2
        if not path:
            continue
        if status == "D":
            deleted.append(path)
        else:
            changed.append(path)
    staged = [p for p in _git_ok(["diff", "--name-only", "-z", backup_ref + "^", backup_ref + "^2"]).split("\0") if p]
    untracked = []
    if _run_git(["rev-parse", "--verify", "--quiet", backup_ref + "^3"]).get("ok"):
        untracked = [p for p in _git_ok(["ls-tree", "-r", "--name-only", "-z", backup_ref + "^3"]).split("\0") if p]
    return changed, deleted, staged, untracked


def _park_large_untracked(journal):
    """Move large untracked files out of the worktree before stash/bundle so backup stays fast."""
    parked = []
    listing = _run_git(["ls-files", "--others", "--exclude-standard", "-z"], _TIMEOUT)
    if not listing.get("ok"):
        return parked
    root = os.path.realpath(BASE)
    park_dir = os.path.join(_JOURNAL_DIR, "parked", journal["id"])
    for rel in listing["stdout"].split("\0"):
        if not rel:
            continue
        try:
            full = os.path.realpath(os.path.join(BASE, _validate_repo_path(rel)))
        except UpdateError:
            continue
        if os.path.commonpath([root, full]) != root:
            continue
        try:
            if os.path.getsize(full) <= _PARK_THRESHOLD:
                continue
        except OSError:
            continue
        dest = os.path.join(park_dir, *rel.split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        os.replace(full, dest)
        parked.append({"path": rel, "parked_path": os.path.relpath(dest, BASE).replace(os.sep, "/")})
    if parked:
        journal["parked_files"] = parked
    return parked


def _unpark_files(journal):
    """Return parked untracked files to the worktree after the operation finishes."""
    parked = journal.get("parked_files") or []
    conflicts = []
    for item in parked:
        src = os.path.join(BASE, item["parked_path"])
        if not os.path.exists(src):
            continue
        try:
            dst = os.path.join(BASE, _validate_repo_path(item["path"]))
        except UpdateError:
            conflicts.append(item["path"])
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.lexists(dst):
            os.replace(dst, dst + ".update-conflict")
            conflicts.append(item["path"])
        os.replace(src, dst)
    if parked:
        journal.pop("parked_files", None)
    for path in conflicts:
        journal.setdefault("restore_conflicts", [])
        if path not in journal["restore_conflicts"]:
            journal["restore_conflicts"].append(path)
    return conflicts


def _restore_local_changes(backup_ref, old_head, new_head):
    """Сначала stash apply --index; при конфликте — детерминированный fallback:
    worktree приводится к состоянию stash напрямую (без merge-конфликтов),
    staged — через reset <stash^2> -- path, удаления и untracked — отдельно.
    Локальные версии конфликтующих путей не теряются: они в backup ref и bundle."""
    result = _run_git(["stash", "apply", "--index", backup_ref], _TIMEOUT)
    if result["ok"]:
        return {"ok": True, "mode": "stash-index", "conflicts": []}
    changed, deleted, staged, untracked = _stash_file_lists(backup_ref)
    local_paths = set(changed) | set(deleted)
    update_files = set()
    if old_head and new_head:
        update_files = {p for p in _git_ok(["diff", "--name-only", "-z", old_head, new_head]).split("\0") if p}
    conflicts = set(local_paths & update_files)
    if untracked:
        head_tracked = {p for p in _git_ok(["ls-tree", "-r", "--name-only", "-z", "HEAD"]).split("\0") if p}
        conflicts |= set(untracked) & head_tracked
    root = os.path.realpath(BASE)
    try:
        for path in changed:
            _git_ok(["checkout", backup_ref, "--", path])
        if staged:
            _git_ok(["reset", "-q", backup_ref + "^2", "--"] + staged)
        for path in deleted:
            try:
                rel = _validate_repo_path(path)
            except UpdateError:
                conflicts.add(path)
                continue
            full = os.path.join(root, *rel.split("/"))
            if os.path.lexists(full):
                info = os.lstat(full)
                if stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
                    os.remove(full)
        if untracked:
            _git_ok(["checkout", backup_ref + "^3", "--"] + untracked)
    except UpdateError as exc:
        return {"ok": False, "error": str(exc)[:3000], "conflicts": sorted(conflicts)}
    return {"ok": True, "mode": "checkout-fallback", "conflicts": sorted(conflicts)}

def _git_operation_in_progress():
    active = []
    for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply"):
        raw_path = _git_ok(["rev-parse", "--git-path", marker])
        path = raw_path if os.path.isabs(raw_path) else os.path.join(BASE, raw_path)
        if os.path.exists(path):
            active.append(marker)
    return active


def _branch_and_upstream():
    branch = _git_ok(["symbolic-ref", "--quiet", "--short", "HEAD"])
    upstream = _git_ok(["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"])
    if "/" not in upstream:
        raise UpdateError("Upstream не распознан: %s" % upstream, "upstream_invalid")
    remote, remote_branch = upstream.split("/", 1)
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", remote):
        raise UpdateError("Недопустимое имя remote", "remote_invalid")
    if not re.fullmatch(r"[A-Za-z0-9._/-]{1,200}", remote_branch) or ".." in remote_branch:
        raise UpdateError("Недопустимое имя upstream-ветки", "branch_invalid")
    return branch, upstream, remote, remote_branch


def _validate_official_remote(remote):
    url = _git_ok(["remote", "get-url", remote])
    parsed = urlparse(url)
    path = (parsed.path or "").rstrip("/")
    try:
        port = parsed.port
    except ValueError:
        port = -1
    if (parsed.scheme != "https" or parsed.hostname != _ALLOWED_REMOTE_HOST
            or port not in (None, 443) or parsed.username or parsed.password
            or parsed.query or parsed.fragment
            or path.removesuffix(".git") != _ALLOWED_REMOTE_PATH):
        raise UpdateError(
            "Обновление разрешено только из официального HTTPS-репозитория "
            "https://github.com/dreamkinRU/drmAIcu. Текущий remote не прошёл проверку.",
            "remote_not_trusted", 403,
        )


def _changed_files(status_text):
    files = []
    for line in status_text.splitlines():
        if not line or line.startswith("#"):
            continue
        if line.startswith("1 "):
            parts = line.split(" ", 8)
            if len(parts) == 9:
                files.append(parts[8])
        elif line.startswith("2 "):
            parts = line.split(" ", 9)
            if len(parts) == 10:
                files.append(parts[9])
        elif line.startswith("? "):
            files.append(line[2:])
        elif line.startswith("u "):
            parts = line.split(" ", 10)
            if len(parts) == 11:
                files.append(parts[10])
    return sorted(set(files))


def _target_version(head):
    try:
        source = _git_ok(["show", head + ":version.py"])
        for node in ast.parse(source).body:
            if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "VERSION" for target in node.targets):
                value = ast.literal_eval(node.value)
                if isinstance(value, str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value):
                    return value
    except (SyntaxError, ValueError, UpdateError):
        pass
    raise UpdateError("Не удалось определить целевую версию.", "target_version_invalid")


def _restart_health(journal):
    """Called via the running API, not an external full-system health guarantee."""
    head = journal.get("remote_head")
    if not head:
        raise UpdateError("Недостаточно данных для проверки рестарта.", "restart_metadata_missing")
    target = journal.get("target_version") or _target_version(head)
    if _git_ok(["rev-parse", "HEAD"]) != head:
        raise UpdateError("HEAD не совпадает с целевым.", "restart_head_mismatch")
    if RUNNING_VERSION != target:
        raise UpdateError("Запущена другая версия ядра.", "restart_version_mismatch")
    if _git_operation_in_progress() or _git_ok(["ls-files", "-u"]):
        raise UpdateError("Обнаружена незавершённая Git-операция.", "restart_git_conflict")
    if any(not step.get("ok") for step in journal.get("environment_steps", [])):
        raise UpdateError("Подготовка окружения не завершена.", "restart_environment_failed")
    summary = journal.get("change_summary") or {}
    expected_frontend = journal.get("frontend_fingerprint")
    if expected_frontend and summary.get("frontend_changed"):
        actual_frontend = _frontend_facts()
        if actual_frontend.get("fingerprint") != expected_frontend:
            raise UpdateError(
                "Фактическая сборка frontend (dist/) не совпадает с ожидаемой после обновления.",
                "restart_frontend_mismatch",
            )
        return {"version": RUNNING_VERSION, "head": head, "api": "responding",
                "frontend_fingerprint": actual_frontend.get("fingerprint"), "frontend_assets": actual_frontend.get("assets")}
    return {"version": RUNNING_VERSION, "head": head, "api": "responding"}


def _run_environment_step(label, argv):
    """Retry only transient npm sharing failures; never kill unrelated processes."""
    for attempt in range(3):
        proc = subprocess.run(
            argv, cwd=BASE, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=900,
            shell=False, env={**os.environ, "CI": "1", "GIT_TERMINAL_PROMPT": "0"},
        )
        output = ((proc.stderr or "") + "\n" + (proc.stdout or "")).upper()
        locked = label == "npm" and any(code in output for code in ("EPERM", "EBUSY"))
        if proc.returncode == 0 or not locked or attempt == 2:
            return proc
        time.sleep(2 ** attempt)


def _read_update_diff(old_head, new_head):
    result = _run_git(["diff", "--name-only", "-z", old_head, new_head], 30)
    if not result["ok"]:
        raise UpdateError("Не удалось определить изменённые файлы обновления", "diff_failed")
    files = sorted({name for name in result["stdout"].split("\0") if name})
    diff_stat = ""
    try:
        stat_res = _run_git(["diff", "--stat", old_head, new_head], 30)
        if stat_res["ok"]:
            diff_stat = "\n".join(stat_res["stdout"].splitlines()[:400])
    except Exception:
        diff_stat = ""
    return {
        "files": files,
        "diff_stat": diff_stat,
        "python_changed": any(name.endswith(".py") for name in files),
        "requirements_changed": "requirements.txt" in files,
        "npm_lock_changed": "package-lock.json" in files,
        "frontend_changed": any(name.startswith("src/") or name in ("vite.config.js", "package.json", "package-lock.json", "index.html", "vite-rollback-plugin.js") for name in files),
    }


class UpdateManager:
    """Трёхэтапный процесс с устойчивым журналом и явными барьерами подтверждения."""

    def history(self):
        records = _upd_history.history_records(_JOURNAL_DIR, _git_ok, _version_or_none)
        return {"success": True, "history": records}

    def progress(self):
        # Atomic journal replacement makes this a read-only snapshot without waiting for npm.
        try:
            with open(_JOURNAL_PATH, encoding="utf-8") as stream:
                record = json.load(stream)
            progress = {key: record.get(key) for key in ("id", "state", "active_step", "updated_at", "created_at", "ahead", "behind")}
            progress["events"] = [{key: event.get(key) for key in ("at", "state", "step", "code")}
                                  for event in record.get("events", [])[-200:]]
            progress["environment_steps"] = [{key: step.get(key) for key in ("step", "ok", "code", "at", "diagnostic")}
                                             for step in record.get("environment_steps", [])]
            return {"success": True, "progress": progress}
        except (OSError, ValueError, AttributeError):
            return {"success": True, "progress": {}}

    def refresh_remote(self, min_interval=5.0):
        """Auto-check network probe for the polled /api/updates/versions: conditional REST
        probe (ETag/304, не расходует rate limit), fallback на ls-remote (git-протокол,
        вне лимитов REST). Fetch only when the upstream head moved. Throttled + busy-guarded;
        never raises."""
        now = time.monotonic()
        with _REMOTE_REFRESH_LOCK:
            if _REMOTE_REFRESH["busy"] or (now - _REMOTE_REFRESH["ts"]) < min_interval:
                return False
            _REMOTE_REFRESH["busy"] = True
        try:
            _branch, _upstream, remote, remote_branch = _branch_and_upstream()
            _validate_official_remote(remote)
            head_ref = "refs/heads/%s" % remote_branch
            track_ref = "refs/remotes/%s/%s" % (remote, remote_branch)
            probe = _github_head_sha(remote_branch)
            if probe == "unchanged":
                _REMOTE_REFRESH["ts"] = time.monotonic()
                return False
            if probe:
                remote_sha = probe
            else:
                out = _git_ok(["ls-remote", remote, head_ref], timeout=8)
                parts = out.split()
                remote_sha = parts[0] if parts else None
            if not remote_sha:
                return False
            try:
                local_sha = _git_ok(["rev-parse", "--verify", track_ref], timeout=5)
            except UpdateError:
                local_sha = None
            if remote_sha != local_sha:
                _git_ok(["fetch", "--no-tags", remote, remote_branch], timeout=30)
                _REMOTE_REFRESH["ts"] = time.monotonic()
                return True
            _REMOTE_REFRESH["ts"] = time.monotonic()
            return False
        except UpdateError:
            return False
        finally:
            with _REMOTE_REFRESH_LOCK:
                _REMOTE_REFRESH["busy"] = False

    def push_main(self, mode="push"):
        """One-click push of local main to the official origin/main (origin-guarded at the route).

        mode:
          - "push"   — fast-forward only; если main отстаёт от origin/main, 409 behind_remote;
          - "rebase" — fetch + pull --rebase на origin/main, затем push (нужно чистое дерево);
          - "lease"  — push --force-with-lease (локально переписанная история main, защищено lease).
        """
        if mode not in ("push", "rebase", "lease"):
            raise UpdateError("Неизвестный режим push: %r (ожидается push|rebase|lease)" % mode, "invalid_push_mode", 422)
        with _LOCK, _process_lock(), _repo_lock():
            branch, _upstream, remote, remote_branch = _branch_and_upstream()
            if branch != "main":
                raise UpdateError("Текущая ветка: %s (нужна main)" % branch, "not_main_branch", 409)
            if remote_branch != "main":
                raise UpdateError("Upstream-ветка: %s (нужна main)" % remote_branch, "not_main_upstream", 409)
            _validate_official_remote(remote)
            head = _git_ok(["rev-parse", "HEAD"])
            _git_ok(["fetch", "--no-tags", remote], _TIMEOUT)
            remote_ref = "refs/remotes/%s/main" % remote
            lr = _git_ok(["rev-list", "--left-right", "--count", "HEAD...%s" % remote_ref], timeout=10).split()
            ahead, behind = int(lr[0]), int(lr[1])
            if ahead == 0 and behind == 0:
                return {"success": True, "pushed": False, "head": head, "count": 0, "mode": mode,
                        "note": "нечего пушить: HEAD == origin/main"}
            if mode == "push":
                if behind > 0:
                    raise UpdateError(
                        "main отстаёт от origin/main на %d коммитов — сначала rebase (режим rebase в кнопке «Залить»)" % behind,
                        "behind_remote", 409, details={"ahead": ahead, "behind": behind})
                _git_ok(["push", remote, "main:main"], timeout=60)
                return {"success": True, "pushed": True, "head": head, "count": ahead, "mode": mode}
            if mode == "rebase":
                dirty = _git_ok(["status", "--porcelain"], timeout=10).strip()
                if dirty:
                    files = [ln[3:].strip() for ln in dirty.splitlines() if ln[3:].strip()][:20]
                    raise UpdateError(
                        "Рабочее дерево не чистое — rebase невозможен. Закоммитьте или stash. Мешают файлы: " + ", ".join(files),
                        "dirty_worktree", 409, details={"files": files})
                _git_ok(["pull", "--rebase", remote, "main"], timeout=180)
                new_head = _git_ok(["rev-parse", "HEAD"])
                _git_ok(["push", remote, "main:main"], timeout=60)
                return {"success": True, "pushed": True, "rebased": True, "head": new_head, "count": ahead, "mode": mode}
            # mode == "lease"
            _git_ok(["push", "--force-with-lease", remote, "main:main"], timeout=60)
            return {"success": True, "pushed": True, "head": head, "count": ahead, "mode": mode, "force": True}

    def merge_pr(self, number):
        """Merge an open PR into local main and push to the official origin/main (origin-guarded at the route).

        Разрешён только merge при checks green/none (draft PR без запущенного CI — none).
        Merge без проверок (force) удалён: красный/ожидающий CI, конфликты, dirty worktree и
        head-mismatch всегда блокируют merge. Обновить ветку PR и перепроверить — update_pr_branch()."""
        if not isinstance(number, int) or isinstance(number, bool) or not (1 <= number <= 1000000):
            raise UpdateError("Некорректный номер PR.", "invalid_pr_number", 422)
        with _LOCK, _process_lock(), _repo_lock():
            branch, _upstream, remote, remote_branch = _branch_and_upstream()
            if branch != "main":
                raise UpdateError("Текущая ветка: %s (нужна main)" % branch, "not_main_branch", 409)
            if remote_branch != "main":
                raise UpdateError("Upstream-ветка: %s (нужна main)" % remote_branch, "not_main_upstream", 409)
            _validate_official_remote(remote)
            old_head = _git_ok(["rev-parse", "HEAD"], timeout=10)
            dirty = _git_ok(["status", "--porcelain"], timeout=10).strip()
            if dirty:
                files = [ln[3:].strip() for ln in dirty.splitlines() if ln[3:].strip()][:20]
                raise UpdateError(
                    "Рабочее дерево не чистое — закоммитьте или stash перед слиянием PR. Мешают файлы: " + ", ".join(files),
                    "dirty_worktree", 409, details={"files": files},
                )
            prs = _open_prs(force=True)
            pr = next((item for item in prs if item.get("number") == number), None)
            if pr is None:
                # повторный клик по уже залитому PR — не ошибка, а дружелюбный no-op
                merged = next((m for m in _merged_prs(limit=50) if m.get("number") == number), None)
                if merged:
                    return {"success": True, "merged": True, "already_merged": True, "number": number,
                            "head": merged.get("sha"), "title": merged.get("subject"),
                            "applied": merged.get("applied"),
                            "note": "PR #%d уже залит в main (%s)%s" % (
                                number, merged.get("sha") or "?",
                                ", применён локально" if merged.get("applied") else ", но ещё не применён локально — запустите обновление")}
                raise UpdateError("PR #%d не открыт или недоступен." % number, "pr_not_open", 404)
            # Разрешаем merge при green и при none (draft PR без запущенного CI) — red/pending блокируем.
            # Push в origin/main всё равно защищён ruleset на GitHub (merge_gate/owner-bypass).
            if pr.get("checks") not in ("green", "none"):
                raise UpdateError("PR #%d: проверки не зелёные (статус: %s) — сливать нельзя. Обновите ветку PR и дождитесь green CI (update_pr_branch)." % (number, pr.get("checks")), "pr_checks_not_green", 409)
            _git_ok(["fetch", "--no-tags", remote, "pull/%d/head" % number], timeout=60)
            sha = _git_ok(["rev-parse", "FETCH_HEAD"], timeout=10)
            expected = pr.get("sha")
            if expected and sha != expected:
                raise UpdateError("HEAD PR #%d изменился на GitHub (%s != %s)." % (number, sha[:12], str(expected)[:12]), "pr_head_mismatch", 409)
            mt = _run_git(["merge-tree", "--write-tree", "HEAD", "FETCH_HEAD"], timeout=60)
            mt_out = (mt["stdout"] or "") + (mt["stderr"] or "")
            if "CONFLICT" in mt_out:
                conflict_files = _conflict_files_from_merge_tree(mt["stdout"]) or ["?"]
                head_ref = str(pr.get("head") or "").strip()
                rebased = bool(head_ref) and _rebase_pr_onto_main(remote, number, head_ref)
                if rebased:
                    raise UpdateError(
                        "PR #%d конфликтовал с main (файлы: %s). Ветка PR автоматически ребейжена на свежий main и запушена — проверки перезапустятся. Повторите «Залить в main» после зелёного CI." % (number, ", ".join(conflict_files[:8])),
                        "pr_rebased_onto_main", 409, details={"files": conflict_files},
                    )
                raise UpdateError(
                    "Merge conflict в PR #%d (файлы: %s). Авто-ребейз ветки не удался — обновите ветку PR на свежий main вручную и повторите." % (number, ", ".join(conflict_files[:8])),
                    "merge_conflict", 409, details={"files": conflict_files},
                )
            title = re.sub(r"\s+", " ", str(pr.get("title") or "")).strip()[:180] or ("PR #%d" % number)
            try:
                _git_ok(["merge", "--no-ff", "FETCH_HEAD", "-m", "Merge PR #%d: %s" % (number, title)], timeout=120)
            except UpdateError as exc:
                try:
                    _git_ok(["merge", "--abort"], timeout=10)
                except UpdateError:
                    pass
                raise UpdateError("Не удалось слить PR #%d: %s" % (number, str(exc)[:400]), "merge_failed", 409)
            # Автоинкремент версии (скилл ui-contracts): patch = BASE_PATCH + коммиты с BASE_SHA,
            # релизные файлы из счёта исключены. Bump — отдельным коммитом между merge и push;
            # любая ошибка bump'а не роняет merge (fail-safe).
            auto_version = None
            try:
                from core.updater import versioning as _versioning
                cand = _versioning.compute_auto_version(BASE, git_runner=lambda args, timeout=30: _git_ok(args, timeout=timeout))
                if cand and cand != RUNNING_VERSION:
                    _versioning.apply_version(BASE, cand)
                    _git_ok(["add", "version.py", "package.json", "package-lock.json", "README.md", "docs"], timeout=30)
                    _git_ok(["commit", "-m", "chore(release): auto version %s" % cand], timeout=30)
                    auto_version = cand
            except Exception:
                auto_version = None
            try:
                _git_ok(["push", remote, "main:main"], timeout=60)
            except UpdateError as exc:
                raise UpdateError(
                    "Push в origin/main отклонён (ruleset/merge_gate): PR с green checks мержится через merge_gate + одноразовый OTP (бейдж в шапке). Детали: %s" % str(exc)[:300],
                    "push_rejected_use_merge_gate", 409,
                )
            post = {"frontend_rebuilt": None, "restart_required": False, "change_summary": None}
            try:
                new_head = _git_ok(["rev-parse", "HEAD"], timeout=10)
                summary = _read_update_diff(old_head, new_head)
                post["change_summary"] = {key: summary[key] for key in ("python_changed", "requirements_changed", "npm_lock_changed", "frontend_changed")}
                post["restart_required"] = bool(summary["python_changed"] or summary["requirements_changed"])
                if summary["frontend_changed"]:
                    npm = "npm.cmd" if os.name == "nt" else "npm"
                    proc = _run_environment_step("frontend_build", [npm, "run", "build"])
                    if proc.returncode == 0:
                        post["frontend_rebuilt"] = True
                        post["frontend_fingerprint"] = _frontend_facts().get("fingerprint")
                    else:
                        post["frontend_rebuilt"] = False
                        post["frontend_build_error"] = ((proc.stderr or "") + "\n" + (proc.stdout or ""))[-500:]
            except Exception as exc:
                post["frontend_rebuilt"] = None
                post["postmerge_error"] = str(exc)[:300]
            return {"success": True, "merged": True, "pushed": True, "number": number, "head": sha, "title": title, "auto_version": auto_version, **post}

    def pr_conflicts(self, number):
        """Read-only (кроме fetch): список конфликтных файлов PR #N с hunk'ами ours/theirs.
        Мержит PR head в свежий origin/main в temp worktree — рабочее дерево не трогается."""
        if not isinstance(number, int) or isinstance(number, bool) or not (1 <= number <= 1000000):
            raise UpdateError("Некорректный номер PR.", "invalid_pr_number", 422)
        with _LOCK, _process_lock():
            branch, _upstream, remote, _rb = _branch_and_upstream()
            if branch != "main":
                raise UpdateError("Текущая ветка: %s (нужна main)" % branch, "not_main_branch", 409)
            _validate_official_remote(remote)
            prs = _open_prs(force=True)
            pr = next((item for item in prs if item.get("number") == number), None)
            if pr is None:
                raise UpdateError("PR #%d не открыт или недоступен." % number, "pr_not_open", 404)
            head, base, files = _pr_conflict_map(remote, number)
            expected = pr.get("sha")
            if expected and head != expected:
                raise UpdateError("HEAD PR #%d изменился на GitHub (%s != %s)." % (number, head[:12], str(expected)[:12]), "pr_head_mismatch", 409)
            return {"success": True, "number": number, "title": pr.get("title"), "head": head,
                    "head_ref": pr.get("head"), "base": base,
                    "files": [{"path": p, "hunks": _parse_conflict_hunks(t)} for p, t in sorted(files.items())]}

    def resolve_pr(self, number, resolutions, message=None):
        """ADR-17 C2: применяет ручные резолюции hunks, коммитит в temp worktree и пушит
        (--force-with-lease) в ветку PR. Гейты: main, PR открыт, head не изменился,
        все конфликтные файлы resolved со всеми hunk'ами, валидный head_ref."""
        if not isinstance(number, int) or isinstance(number, bool) or not (1 <= number <= 1000000):
            raise UpdateError("Некорректный номер PR.", "invalid_pr_number", 422)
        if not isinstance(resolutions, list):
            raise UpdateError("resolutions должен быть списком.", "invalid_resolutions", 422)
        if message is not None and (not isinstance(message, str) or not message.strip() or len(message) > 500):
            raise UpdateError("Некорректное сообщение коммита.", "invalid_message", 422)
        res_map = {}
        for r in resolutions:
            if not isinstance(r, dict) or not r.get("resolved") is True:
                continue
            path = r.get("path")
            if not isinstance(path, str) or not path or path.startswith("/") or ".." in path.split("/"):
                raise UpdateError("Некорректный путь файла резолюции.", "invalid_resolutions", 422)
            hunks = {}
            for h in r.get("hunks") or []:
                if not isinstance(h, dict) or not isinstance(h.get("id"), int):
                    raise UpdateError("Некорректный hunk резолюции.", "invalid_resolutions", 422)
                choice = h.get("choice")
                if choice not in ("ours", "theirs", "both"):
                    raise UpdateError("choice должен быть ours/theirs/both.", "invalid_resolutions", 422)
                if choice == "both" and not isinstance(h.get("text"), str):
                    raise UpdateError("Для choice=both нужен text.", "invalid_resolutions", 422)
                hunks[h["id"]] = {"choice": choice, "text": h.get("text") or ""}
            res_map[path] = hunks
        with _LOCK, _process_lock(), _repo_lock():
            branch, _upstream, remote, _rb = _branch_and_upstream()
            if branch != "main":
                raise UpdateError("Текущая ветка: %s (нужна main)" % branch, "not_main_branch", 409)
            _validate_official_remote(remote)
            prs = _open_prs(force=True)
            pr = next((item for item in prs if item.get("number") == number), None)
            if pr is None:
                raise UpdateError("PR #%d не открыт или недоступен." % number, "pr_not_open", 404)
            head_ref = str(pr.get("head") or "").strip()
            if not re.fullmatch(r"[A-Za-z0-9._/-]+", head_ref) or head_ref in ("main", "HEAD") or head_ref.startswith("-") or ".." in head_ref:
                raise UpdateError("Некорректная ветка PR: %r" % head_ref, "invalid_head_ref", 409)
            head, base, files = _pr_conflict_map(remote, number)
            expected = pr.get("sha")
            if expected and head != expected:
                raise UpdateError("HEAD PR #%d изменился на GitHub (%s != %s)." % (number, head[:12], str(expected)[:12]), "pr_head_mismatch", 409)
            if not files:
                raise UpdateError("У PR #%d нет конфликтов с main — резолюция не нужна." % number, "no_conflicts", 409)
            missing = [p for p in files if p not in res_map]
            if missing:
                raise UpdateError("Не все конфликтные файлы разрешены: %s" % ", ".join(missing[:8]), "unresolved_conflicts", 409, details={"files": missing})
            for path, hunks in res_map.items():
                parsed = _parse_conflict_hunks(files[path])
                absent = [h["id"] for h in parsed if h["id"] not in hunks]
                if absent:
                    raise UpdateError("В файле %s не разрешены hunks: %s" % (path, absent), "unresolved_conflicts", 409, details={"files": [path]})
            msg = (message or "").strip() or ("Resolve conflict in %s (ADR-17) — PR #%d" % (", ".join(sorted(files)[:3]), number))
            new_head = _resolve_pr_in_worktree(remote, number, head_ref, head, files, res_map, msg)
            try:
                from core.roadmap_journal import append_record
                append_record(rec={"type": "decision", "id": "ADR17-PR%d-%s" % (number, head[:8]),
                                   "date": _now()[:10].split("-")[2] + "." + _now()[:10].split("-")[1] + "." + _now()[:10].split("-")[0],
                                   "refs": ["PR #%d" % number, head_ref],
                                   "summary": "ADR-17 C2 resolve PR #%d: %s" % (number, ", ".join(sorted(res_map)))[:500]})
            except Exception:
                pass
            with _PR_LOCK:
                _PR_CACHE["data"] = None
                _PR_CACHE["ts"] = 0.0
            return {"success": True, "number": number, "head": new_head, "old_head": head, "head_ref": head_ref,
                    "pushed": True, "files": sorted(res_map), "message": msg}

    def delete_branch(self, branch):
        """Удалить remote-ветку origin/<branch> (git push origin --delete).

        Только после merge PR или для веток без PR — проверка: main/HEAD и подозрительные
        имена запрещены. Локальный репозиторий не трогаем.
        """
        name = str(branch or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9._/-]+", name) or name in ("main", "HEAD") or name.startswith("-") or ".." in name:
            raise UpdateError("Некорректное имя ветки.", "invalid_branch", 422)
        with _LOCK, _process_lock():
            _git_ok(["push", "origin", "--delete", name], timeout=60)
            try:
                _git_ok(["fetch", "origin", "--prune"], timeout=30)
            except UpdateError:
                pass
        with _PR_LOCK:
            _BRANCHES_CACHE["data"] = None
            _BRANCHES_CACHE["ts"] = 0.0
        return {"success": True, "branch": name}

    def retest_pr(self, number):
        """Rerun failed CI workflow runs on the PR head branch (gh run rerun --failed). Local repo untouched."""
        if not isinstance(number, int) or isinstance(number, bool) or not (1 <= number <= 1000000):
            raise UpdateError("Некорректный номер PR.", "invalid_pr_number", 422)
        view = _gh_run(["pr", "view", str(number), "--repo", _REPO_SLUG, "--json", "headRefName,state"], timeout=20)
        if not view:
            raise UpdateError("PR #%d не найден через gh." % number, "pr_not_found", 404)
        try:
            pr = json.loads(view)
        except ValueError:
            raise UpdateError("gh вернул не JSON для PR #%d." % number, "gh_bad_json", 502)
        if str(pr.get("state") or "").upper() != "OPEN":
            raise UpdateError("PR #%d не open (state=%s) — ретест недоступен." % (number, pr.get("state")), "pr_not_open", 409)
        branch = str(pr.get("headRefName") or "").strip()
        if not branch:
            raise UpdateError("У PR #%d нет head-ветки." % number, "pr_no_branch", 409)
        rerun, runs_found = _rerun_failed_ci_runs(branch)
        if rerun:
            note = "Перезапущено CI-run'ов: %d (ветка %s)" % (rerun, branch)
        elif runs_found:
            note = "Нет упавших CI-run'ов на ветке %s — ретестить нечего." % branch
        else:
            note = "На ветке %s нет запусков CI (возможно, draft-PR без CI) — ретестить нечего." % branch
        return {"success": True, "number": number, "branch": branch, "rerun": rerun, "runs_found": runs_found, "note": note}

    def update_pr_branch(self, number):
        """Rebase PR head branch onto fresh origin/main (temp worktree, push back) and rerun failed CI runs.
        Local checkout untouched; never merges — only updates the branch so CI can go green."""
        if not isinstance(number, int) or isinstance(number, bool) or not (1 <= number <= 1000000):
            raise UpdateError("Некорректный номер PR.", "invalid_pr_number", 422)
        view = _gh_run(["pr", "view", str(number), "--repo", _REPO_SLUG, "--json", "headRefName,state"], timeout=20)
        if not view:
            raise UpdateError("PR #%d не найден через gh." % number, "pr_not_found", 404)
        try:
            pr = json.loads(view)
        except ValueError:
            raise UpdateError("gh вернул не JSON для PR #%d." % number, "gh_bad_json", 502)
        if str(pr.get("state") or "").upper() != "OPEN":
            raise UpdateError("PR #%d не open (state=%s) — обновлять ветку нельзя." % (number, pr.get("state")), "pr_not_open", 409)
        branch = str(pr.get("headRefName") or "").strip()
        if not branch:
            raise UpdateError("У PR #%d нет head-ветки." % number, "pr_no_branch", 409)
        rebased = _rebase_pr_onto_main("origin", number, branch)
        rerun, runs_found = _rerun_failed_ci_runs(branch)
        if rebased and rerun:
            note = "Ветка %s ребейзнута на свежий main, перезапущено CI-run'ов: %d — ждите green" % (branch, rerun)
        elif rebased:
            note = "Ветка %s ребейзнута на свежий main — CI перезапустится сам" % branch
        elif rerun:
            note = "Перезапущено CI-run'ов: %d (ветка %s уже свежая)" % (rerun, branch)
        else:
            note = "Ветка %s уже свежая, упавших CI-run'ов нет" % branch
        return {"success": True, "number": number, "branch": branch, "rebased": rebased, "rerun": rerun, "runs_found": runs_found, "note": note}

    def versions(self, refresh_remote=False, force_prs=False):
        """Read local version facts without waiting for the update operation lock.
        origin/main is a cached Git ref, not a fresh network query.
        With refresh_remote=True a throttled probe runs first (auto-poll path); that hot
        path is wrapped in a short-TTL stale-while-revalidate snapshot: repeated polls
        (extra browser tabs, overlapping UI timers) share one computation instead of
        each spawning a dozen git subprocesses. force_prs always computes fresh.
        Включает фактическую версию статического frontend (dist/)."""
        if force_prs or not refresh_remote:
            return self._versions_uncached(refresh_remote=refresh_remote, force_prs=force_prs)
        now = time.monotonic()
        with _VERSIONS_SNAPSHOT_LOCK:
            snap = _VERSIONS_SNAPSHOT
            snap["consumer_ts"] = now
            if snap["data"] is not None:
                if (now - snap["ts"]) < _snapshot_ttl():
                    return copy.deepcopy(snap["data"])
                if snap["busy"]:
                    return copy.deepcopy(snap["data"])
            snap["busy"] = True
        try:
            result = self._versions_uncached(refresh_remote=True, force_prs=False)
        except BaseException:
            with _VERSIONS_SNAPSHOT_LOCK:
                _VERSIONS_SNAPSHOT["busy"] = False
            raise
        _store_versions_snapshot(result)
        return copy.deepcopy(result)

    def versions_snapshot(self):
        """Атомарная пара (rev, deepcopy данных) для GET /api/updates/versions:
        при живом поллере это O(1)-чтение; иначе ленивое вычисление с записью.
        Read-path никогда не 500: при сбое вычисления отдаётся устаревший снапшот,
        а при его отсутствии — структурированный UpdateError 503."""
        now = time.monotonic()
        with _VERSIONS_SNAPSHOT_LOCK:
            snap = _VERSIONS_SNAPSHOT
            snap["consumer_ts"] = now
            if snap["data"] is not None and (now - snap["ts"]) < _snapshot_ttl():
                return int(snap["rev"]), copy.deepcopy(snap["data"])
        try:
            self.versions(refresh_remote=True, force_prs=False)
        except Exception:
            with _VERSIONS_SNAPSHOT_LOCK:
                snap = _VERSIONS_SNAPSHOT
                if snap["data"] is not None:
                    return int(snap["rev"]), copy.deepcopy(snap["data"])
            raise UpdateError("versions snapshot unavailable", "snapshot_unavailable", 503)
        with _VERSIONS_SNAPSHOT_LOCK:
            snap = _VERSIONS_SNAPSHOT
            if snap["data"] is None:
                raise UpdateError("versions snapshot unavailable", "snapshot_unavailable", 503)
            return int(snap["rev"]), copy.deepcopy(snap["data"])

    def versions_snapshot_rev(self):
        """Дешёвое чтение rev снапшота для SSE-ленты (без вычислений и deepcopy)."""
        return _versions_snapshot_rev()

    def _versions_uncached(self, refresh_remote=False, force_prs=False):
        if refresh_remote:
            self.refresh_remote()
        # force_prs=True bypasses the open-PR cache TTL (manual "обновить" button in the panel).
        # Автоопрос (refresh_remote) НЕ пробивает TTL: иначе каждое движение origin/main
        # превращало бы следующий versions() в лавину gh-вызовов (thundering herd).
        # Свежесть open_prs на автоопросе гарантирует обычный TTL _PR_MIN_INTERVAL.
        if force_prs:
            _invalidate_checks_cache()

        def read_ref(ref):
            try:
                return _version_or_none(_git_ok(["rev-parse", "--verify", ref]))
            except UpdateError:
                return None
        installed = read_ref("HEAD")
        cached_remote = read_ref("refs/remotes/origin/main")
        head_date = _ref_commit_date("HEAD")
        remote_date = _ref_commit_date("refs/remotes/origin/main")
        # running показываем из git HEAD (как installed), а не из version.py на диске процесса:
        # незакоммиченный локальный autobump не должен порождать "фантомную" версию и вечную
        # надпись "требуется перезапуск" (running != installed).
        return {"success": True, "versions": {
            "running": installed or RUNNING_VERSION,
            "installed": installed,
            "cached_remote": cached_remote,
            "last_pr": {
                "installed": _last_pr_for_ref("HEAD"),
                "remote": _last_pr_for_ref("refs/remotes/origin/main"),
            },
            "frontend": _frontend_facts(),
            "unpushed": _unpushed_commits(),
            "behind": _behind_commits(),
            "open_prs": _open_prs(force=force_prs),
            "open_prs_error": _open_prs_meta()["error"],
            "open_prs_age_sec": _open_prs_meta()["age_sec"],
            "merged_prs": _merged_prs(),
            "branches": _branches(),
            "dirty_count": _dirty_count(),
            "process": {"pid": os.getpid()},
            "dates": {
                "running": head_date,
                "installed": head_date,
                "cached_remote": remote_date,
            },
        }}

    def state(self):
        # Read path не ждёт process lock: панель должна отвечать даже когда другой
        # агент выполняет долгий check/apply (fetch/merge при большом числе обновлений).
        # Journal заменяется атомарно (tmp + os.replace), поэтому snapshot всегда валиден.
        journal = _load_journal()
        if journal.get("state") == "RESTART_REQUIRED" and journal.get("process_pid") != os.getpid():
            try:
                with _LOCK, _process_lock():
                    journal = _load_journal()
                    if journal.get("state") == "RESTART_REQUIRED" and journal.get("process_pid") != os.getpid():
                        try:
                            journal["restart_health"] = _restart_health(journal)
                        except UpdateError as exc:
                            journal["error"] = str(exc)
                            journal["error_code"] = exc.code
                            journal.pop("restart_health", None)
                            readable = bool(_git_ok(["rev-parse", "HEAD"]))
                            if readable:
                                # Детерминированная причина (HEAD/версия/frontend/env): повторный
                                # перезапуск её не изменит, поэтому операция должна стать
                                # завершаемой — иначе check()/incoming() навсегда отдают 423.
                                journal["restart_health_error"] = exc.code
                                journal["restart_health_checked_at"] = _now()
                                if exc.code == "restart_frontend_mismatch":
                                    journal["frontend_rebuild_required"] = True
                            _save_journal(journal)
                            return {"success": True, "journal": journal, "lock_holder": _lock_holder()}
                        journal.pop("error", None)
                        journal.pop("error_code", None)
                        journal["state"] = "COMPLETED"
                        # running_version из git HEAD: незакоммиченный version.py на диске не должен
                        # порождать фантомную версию и вечную надпись "требуется перезапуск"
                        journal["running_version"] = _version_or_none(_git_ok(["rev-parse", "HEAD"])) or RUNNING_VERSION
                        journal["restart_verified_pid"] = os.getpid()
                        journal["restart_verified_at"] = _now()
                        _save_journal(journal)
                        _archive_terminal(journal)
            except UpdateError as exc:
                if exc.code != "update_locked":
                    raise
                # Lock занят другим процессом — отдаём read-only snapshot без ожидания.
        elif journal.get("state") in ("APPLYING", "CODE_UPDATED", "RESTORING", "PREPARING", "RECOVERY_REQUIRED", "UPDATE_NEEDS_REPAIR") and journal.get("process_pid") != os.getpid():
            try:
                with _LOCK, _process_lock():
                    journal = _load_journal()
                    pid = journal.get("process_pid")
                    if journal.get("state") in ("APPLYING", "CODE_UPDATED", "RESTORING", "PREPARING", "RECOVERY_REQUIRED", "UPDATE_NEEDS_REPAIR") and pid != os.getpid() and (pid is None or not _pid_alive(pid)):
                        journal["state"] = "RECOVERY_REQUIRED"
                        journal["error"] = "Операция обновления прервана (pid %s недоступен); доступно восстановление." % pid
                        journal["error_code"] = "operation_interrupted"
                        journal["interrupted_at"] = _now()
                        _save_journal(journal)
            except UpdateError as exc:
                if exc.code != "update_locked":
                    raise
        installed_version = _version_or_none(_git_ok(["rev-parse", "HEAD"]))
        return {"success": True, "journal": {**journal, "running_version": installed_version or RUNNING_VERSION, "installed_version": installed_version }, "frontend": _frontend_facts(), "lock_holder": _lock_holder()}

    def diagnostics(self):
        """Структурированная диагностика: только безопасные поля, без сырого вывода команд и секретов.
        Read-only: не берёт process lock, чтобы не ждать долгую операцию обновления."""
        diagnostics = {
            "journal": {},
            "lock": {},
            "history_records": 0,
            "backups": {},
            "git": {},
            "restart": {},
            "environment_steps": [],
            "frontend": _frontend_facts(),
        }
        # Read-only: journal заменяется атомарно (tmp + os.replace), поэтому snapshot валиден
        # и без _LOCK — иначе diagnostics/overview ждут lock во время долгих check/incoming (fetch/merge до 30с).
        diagnostics["journal"] = {
            "path": os.path.relpath(_JOURNAL_PATH, BASE).replace(os.sep, "/"),
            "orphan_tmp": os.path.exists(_JOURNAL_PATH + ".tmp"),
        }
        try:
            # Read-only diagnostics не чистит orphan tmp — авто-снос только в mutating-путях под process lock (R-162).
            journal = _load_journal(auto_clean_orphan_tmp=False, )
            diagnostics["journal"].update({
                "id": journal.get("id"),
                "state": journal.get("state"),
                "active_step": journal.get("active_step"),
                "created_at": journal.get("created_at"),
                "updated_at": journal.get("updated_at"),
                "ahead": journal.get("ahead"),
                "behind": journal.get("behind"),
                "error_code": journal.get("error_code"),
            })
            diagnostics["environment_steps"] = [
                {key: step.get(key) for key in ("step", "ok", "code", "at", "diagnostic")}
                for step in journal.get("environment_steps", [])
            ]
            pid = journal.get("process_pid")
            diagnostics["restart"] = {
                "pending": journal.get("state") == "RESTART_REQUIRED",
                "pid": pid,
                "pid_alive": _pid_alive(pid) if journal.get("state") == "RESTART_REQUIRED" else None,
                "verified": bool(journal.get("restart_verified_at")),
                "verified_at": journal.get("restart_verified_at"),
            }
        except UpdateError as exc:
            diagnostics["journal"].update({"blocked": True, "error_code": exc.code, "error": str(exc)[:200]})
        lock_path = os.path.join(_JOURNAL_DIR, "operation.lock")
        diagnostics["lock"] = {
            "path": os.path.relpath(lock_path, BASE).replace(os.sep, "/"),
            "present": os.path.exists(lock_path),
            "holder": _lock_holder(),
        }
        try:
            history_dir = os.path.join(_JOURNAL_DIR, "history")
            if os.path.isdir(history_dir):
                diagnostics["history_records"] = len([
                    name for name in os.listdir(history_dir) if re.fullmatch(r"[0-9a-f]{32}\.json", name)
                ])
        except OSError:
            pass
        try:
            backups_dir = os.path.join(_JOURNAL_DIR, "backups")
            bundles = []
            if os.path.isdir(backups_dir):
                for name in os.listdir(backups_dir):
                    if re.fullmatch(r"[0-9a-f]{32}\.bundle", name):
                        full = os.path.join(backups_dir, name)
                        try:
                            bundles.append(os.path.getsize(full))
                        except OSError:
                            bundles.append(0)
            diagnostics["backups"] = {"bundles": len(bundles), "bytes": sum(bundles)}
        except OSError:
            pass
        try:
            branch, upstream, remote, remote_branch = _branch_and_upstream()
            diagnostics["git"] = {
                "head": _git_ok(["rev-parse", "HEAD"]),
                "branch": branch,
                "upstream": upstream,
                "remote": remote,
                "remote_branch": remote_branch,
                "remote_official": True,
            }
            try:
                _validate_official_remote(remote)
            except UpdateError as exc:
                diagnostics["git"]["remote_official"] = False
                diagnostics["git"]["remote_error_code"] = exc.code
        except UpdateError as exc:
            diagnostics["git"] = {"error_code": exc.code}
        return {"success": True, "diagnostics": diagnostics}

    def overview(self):
        """Единый read-model обновлений и патчей (UPD-03): версии + прогресс + диагностика + PATCHMASTER.
        Read-only: не берёт process lock и не перечитывает journal через lock."""
        versions = self.versions()["versions"]
        # Read-only (UPD-04): признак наличия обновления по локальным Git ref, без сети и lock.
        # Версия может совпадать (PR без релиз-бампа), поэтому учитываем и коммиты origin/main,
        # которых нет в локальном HEAD (behind > 0) — иначе «обновления нет» при свежих коммитах.
        behind_count = (versions.get("behind") or {}).get("count") or 0
        # семвер-сравнение: апдейт только когда remote строго новее installed;
        # локально впереди (stale origin/main после ручного merge) — не «даунгрейд»
        installed_t = _version_tuple(versions.get("installed"))
        remote_t = _version_tuple(versions.get("cached_remote"))
        update_available = bool(
            installed_t and remote_t and remote_t > installed_t
        ) or behind_count > 0
        return {"success": True, "overview": {
            "versions": versions,
            "progress": self.progress()["progress"],
            "diagnostics": self.diagnostics()["diagnostics"],
            "patches": _patch_overview(),
            "update_available": update_available,
        }}

    def rebuild_frontend(self):
        """Принудительная пересборка dist/ (npm run build) без git-операций; возвращает свежие frontend facts."""
        if not _REBUILD_LOCK.acquire(blocking=False):
            raise UpdateError("Пересборка фронта уже выполняется — дождитесь завершения.", "rebuild_in_progress", 409)
        try:
            return self._rebuild_frontend_locked()
        finally:
            _REBUILD_LOCK.release()

    def _rebuild_frontend_locked(self):
        with _LOCK, _process_lock(), _repo_lock():
            npm = "npm.cmd" if os.name == "nt" else "npm"
            proc = _run_environment_step("frontend_build", [npm, "run", "build"])
            facts = _frontend_facts()
            if proc.returncode != 0:
                raise UpdateError(
                    "npm run build завершился с кодом %s" % proc.returncode,
                    "frontend_build_failed", 500,
                    details={"stderr": (proc.stderr or "")[-2000:], "stdout": (proc.stdout or "")[-2000:]},
                )
            return {"success": True, "rebuilt": True, "frontend": facts, "frontend_stale": _frontend_stale()}

    def request_restart(self, operation_id):
        with _LOCK, _process_lock():
            journal = _load_journal()
            if journal.get("id") != operation_id or journal.get("state") != "RESTART_REQUIRED":
                raise UpdateError("Перезапуск обновления сейчас недоступен.", "invalid_state")
            from core import win_elev
            if sys.platform == "win32" and not win_elev.is_admin():
                elevated_flag = os.path.join(BASE, "restart-elevated.flag")
                if not os.path.exists(elevated_flag):
                    ok, code, err = win_elev.elevated_relaunch(BASE)
                    if not ok:
                        raise UpdateError(err, code or "elevated_failed", 409)
                    with open(elevated_flag, "w", encoding="ascii") as stream:
                        stream.write("update restart elevated")
                return {"success": True, "elevated": True}
            # Supervisor consumes this flag only after successful preparation.
            with open(os.path.join(BASE, "restart.flag"), "w", encoding="ascii") as stream:
                stream.write("update restart")
            return {"success": True}

    def check(self):
        with _LOCK, _process_lock(), _repo_lock():
            journal = _load_journal()
            # RESTART_REQUIRED перестаёт блокировать новую проверку, если проверка
            # после перезапуска уже провалилась: иначе панель навсегда получает 423,
            # а повторный перезапуск воспроизводит ту же ошибку.
            stuck_restart = (journal.get("state") == "RESTART_REQUIRED"
                             and journal.get("restart_health_error"))
            if journal.get("state") in ("APPLYING", "CODE_UPDATED", "RESTORING", "PREPARING", "RESTART_REQUIRED", "RECOVERY_REQUIRED", "UPDATE_NEEDS_REPAIR") and not stuck_restart:
                raise UpdateError(
                    "Есть незавершённая операция (%s). Сначала завершите восстановление." % journal.get("state"),
                    "operation_incomplete", 423,
                )
            if stuck_restart:
                journal["state"] = "FAILED"
                journal["error_code"] = journal["restart_health_error"]
                journal["error"] = journal.get("error") or "Проверка после перезапуска не прошла (%s)." % journal["restart_health_error"]
                _save_journal(journal)
            branch, upstream, remote, remote_branch = _branch_and_upstream()
            _validate_official_remote(remote)
            before_status = _status()
            fingerprint = _status_fingerprint()
            if _status() != before_status:
                raise UpdateError("Рабочее дерево изменилось во время проверки. Повторите шаг 1.", "working_tree_changed")
            old_head = _git_ok(["rev-parse", "HEAD"])
            remote_stale = False
            fr = _run_git(["fetch", "--no-tags", remote], _TIMEOUT)
            if not fr["ok"]:
                remote_stale = True  # сеть недоступна: работаем с последним кэшем origin
            remote_ref = "refs/remotes/%s/%s" % (remote, remote_branch)
            rv = _run_git(["rev-parse", "--verify", remote_ref], 10)
            if not rv["ok"]:
                raise UpdateError("Нет локального кэша %s и fetch не удался — проверьте сеть." % remote_ref, "remote_unavailable", 503)
            remote_head = rv["stdout"].strip()
            counts = _git_ok(["rev-list", "--left-right", "--count", "HEAD...%s" % remote_ref])
            parts = counts.split()
            if len(parts) != 2:
                raise UpdateError("Не удалось определить ahead/behind", "compare_failed")
            ahead, behind = int(parts[0]), int(parts[1])
            incoming = []
            if behind:
                raw = _git_ok(["log", "--format=%H%x1f%s", "HEAD..%s" % remote_ref, "-n", "100"])
                for line in raw.splitlines():
                    sha, sep, subject = line.partition("\x1f")
                    incoming.append({"sha": sha, "subject": subject if sep else ""})
            plan = {
                "schema": 1,
                "id": uuid.uuid4().hex,
                "state": "CHECKED",
                "created_at": _now(),
                "branch": branch,
                "upstream": upstream,
                "remote": remote,
                "remote_branch": remote_branch,
                "old_head": old_head,
                "remote_head": remote_head,
                "ahead": ahead,
                "behind": behind,
                "local_changes": bool(_changed_files(before_status)),
                "local_files": _changed_files(before_status),
                "status_fingerprint": fingerprint,
                "incoming_commits": incoming,
                "blockers": [],
                "remote_stale": remote_stale,
            }
            if branch != "main" or remote_branch != "main":
                plan["blockers"].append("Автообновление поддерживается только для main, отслеживающей официальный origin/main.")
            if ahead:
                plan["blockers"].append("Локальная ветка содержит собственные коммиты (ahead=%s)." % ahead)
            plan["up_to_date"] = not ahead and not behind
            plan["current_version"] = _version_or_none(old_head)
            plan["target_version"] = _version_or_none(remote_head)
            plan["running_version"] = RUNNING_VERSION
            if any(line.startswith("1 ") and len(line.split(" ", 3)) > 2
                   and line.split(" ", 3)[2].startswith("S")
                   for line in before_status.splitlines()):
                plan["blockers"].append("Обнаружены изменения submodule; автоматическое резервирование для них не поддерживается.")
            if any(line.startswith("u ") for line in before_status.splitlines()):
                plan["blockers"].append("Есть неразрешённые Git-конфликты; сначала завершите merge/rebase вручную.")
            active_git_operations = _git_operation_in_progress()
            if active_git_operations:
                plan["blockers"].append("В Git уже выполняется операция: %s." % ", ".join(active_git_operations))
            plan["change_summary"] = _read_update_diff(old_head, remote_head)
            if any(name == "package.json" for name in plan["change_summary"]["files"]) and not plan["change_summary"]["npm_lock_changed"]:
                plan["blockers"].append("package.json изменён без package-lock.json — зависимости нельзя обновить воспроизводимо.")
            migrations = [
                name for name in plan["change_summary"]["files"]
                if name.endswith(".sql") or "/migrations/" in ("/" + name) or name.startswith("migrations/") or name.startswith("alembic/")
            ]
            plan["migration_files"] = migrations
            if migrations:
                plan["blockers"].append("Обнаружены файлы миграций БД; требуется отдельная проверка миграций до обновления.")
            if journal.get("state") == "CHECKED" and journal.get("id") and journal["id"] != plan["id"]:
                # Другой агент уже сформировал план обновления — фиксируем, что он заменён.
                plan["superseded_operation_id"] = journal["id"]
            _archive_terminal(journal)
            journal = plan
            _save_journal(journal)
            return {"success": True, "plan": journal}

    def incoming(self):
        """Explicit one-click import; each existing stage retains its own guards."""
        with _LOCK:
            # Флаг переживает замену journal планом: провалившаяся проверка frontend
            # после перезапуска должна лечиться пересборкой, а не требовать apply.
            pending_rebuild = bool(_load_journal().get("frontend_rebuild_required"))
            plan = self.check()["plan"]
            if plan.get("blockers"):
                raise UpdateError("Обновление заблокировано: " + " ".join(plan["blockers"]), "update_blocked")
            if plan["behind"] == 0:
                # Код уже применён, но dist мог остаться старым (сбой сборки при prepare) —
                # принудительное обновление обязано пересобрать фронт, иначе stale-уведомление висит.
                stale = _frontend_stale() or pending_rebuild
                rebuilt = None
                rebuild_err = None
                if stale:
                    try:
                        rebuilt = self.rebuild_frontend()["rebuilt"]
                    except UpdateError as exc:
                        # rebuild не должен ронять весь incoming в 500 — отдаём структурированный результат.
                        rebuild_err = {"code": exc.code, "error": str(exc)}
                return {"success": True, "plan": plan, "frontend_stale": stale, "frontend_rebuilt": rebuilt,
                        "rebuild_error": rebuild_err}
            operation_id = plan["id"]
            applied = self.apply(operation_id)["journal"]
            if applied.get("state") != "CODE_UPDATED" or applied.get("id") != operation_id:
                raise UpdateError("Шаг 2 не завершён.", "invalid_state")
            prepared = self.prepare(operation_id)["journal"]
            if prepared.get("id") != operation_id or prepared.get("state") not in ("COMPLETED", "RESTART_REQUIRED"):
                raise UpdateError("Шаг 3 не завершён.", "invalid_state")
            return {"success": True, "journal": prepared}

    def apply(self, operation_id):
        with _LOCK, _process_lock(), _repo_lock():
            journal = _load_journal()
            if journal.get("state") != "CHECKED" or journal.get("id") != operation_id:
                raise UpdateError("План устарел или отсутствует. Выполните повторную проверку.", "plan_stale")
            if journal.get("behind", 0) <= 0:
                raise UpdateError("Нет входящих коммитов для обновления.", "no_update")
            if journal.get("blockers"):
                raise UpdateError("Обновление заблокировано: " + " ".join(journal["blockers"]), "update_blocked")
            branch, upstream, remote, remote_branch = _branch_and_upstream()
            _validate_official_remote(remote)
            if (branch, upstream, remote, remote_branch) != (journal.get("branch"), journal.get("upstream"), journal.get("remote"), journal.get("remote_branch")) or _git_operation_in_progress():
                raise UpdateError("Ветка или состояние Git изменились. Повторите проверку.", "plan_stale")
            # Конкурентные агенты: под lock сверяем план с актуальным состоянием origin,
            # чтобы не применить устаревшую версию поверх свежего мастера.
            _git_ok(["fetch", "--no-tags", remote], _TIMEOUT)
            fresh_remote_head = _git_ok(["rev-parse", "--verify", "refs/remotes/%s/%s" % (remote, remote_branch)])
            if fresh_remote_head != journal.get("remote_head"):
                raise UpdateError(
                    "Целевая версия в плане устарела: origin/%s ушёл вперёд (%s != %s). Повторите проверку обновлений." % (remote_branch, fresh_remote_head[:12], str(journal.get("remote_head"))[:12]),
                    "remote_moved", 409,
                    details={"plan_remote_head": journal.get("remote_head"), "actual_remote_head": fresh_remote_head},
                )
            if _git_ok(["rev-parse", "HEAD"]) != journal.get("old_head"):
                raise UpdateError("HEAD изменился после проверки. Повторите шаг 1.", "plan_stale")
            current_status = _status_fingerprint()
            if current_status != journal.get("status_fingerprint"):
                raise UpdateError("Рабочее дерево или содержимое локальных файлов изменилось после проверки. Повторите шаг 1.", "working_tree_changed")

            journal["started_at"] = _now()
            journal["state"] = "APPLYING"
            journal["active_step"] = "backup" if journal.get("local_changes") else "merge"
            journal["backup_ref"] = None
            _save_journal(journal)
            try:
                if journal.get("local_changes"):
                    journal["active_step"] = "backup:park"
                    _save_journal(journal)
                    _park_large_untracked(journal)
                    _save_journal(journal)
                    backup_id = journal["id"]
                    message = "drmAIcu-update-backup:" + backup_id
                    previous_stash = _run_git(["rev-parse", "--verify", "refs/stash"])
                    backup_ref = "refs/drmaicu/update-backups/" + backup_id
                    journal["backup_ref"] = backup_ref
                    journal["backup_message"] = message
                    journal["previous_stash_oid"] = previous_stash["stdout"].strip() if previous_stash.get("ok") else None
                    _save_journal(journal)
                    journal["active_step"] = "backup:stash"
                    _save_journal(journal)
                    _git_ok(["stash", "push", "--include-untracked", "--message", message], _BACKUP_TIMEOUT)
                    stash_oid = _git_ok(["rev-parse", "--verify", "refs/stash"])
                    if journal.get("previous_stash_oid") == stash_oid:
                        raise UpdateError("Git не создал новую резервную копию локальных изменений", "backup_missing")
                    journal["backup_oid"] = stash_oid
                    _save_journal(journal)
                    _git_ok(["update-ref", backup_ref, stash_oid])
                    _git_ok(["cat-file", "-e", backup_ref + "^{commit}"])
                    journal["active_step"] = "backup:bundle"
                    _save_journal(journal)
                    journal["backup_bundle"] = _create_backup_bundle(backup_id, backup_ref, stash_oid)
                    _save_journal(journal)
                    if _worktree_status():
                        raise UpdateError("После резервирования рабочее дерево не стало чистым", "backup_incomplete")
                    journal["backup_verified"] = True
                    _save_journal(journal)
                journal["active_step"] = "merge"
                _save_journal(journal)
                _git_ok(["merge", "--ff-only", journal["remote_head"]], _TIMEOUT)
                new_head = _git_ok(["rev-parse", "HEAD"])
                if new_head != journal["remote_head"]:
                    raise UpdateError("HEAD после fast-forward не совпал с целевой версией", "head_mismatch")
                journal["new_head"] = new_head
                journal["change_summary"] = journal.get("change_summary") or _read_update_diff(journal["old_head"], new_head)
                # post-merge smoke: до долгих prepare/build проверяем, что код хотя бы компилируется;
                # при падении — RECOVERY_REQUIRED, пока зависимости не тронуты
                smoke_files = [f for f in (journal.get("change_summary") or {}).get("files", []) if f.endswith(".py")]
                if smoke_files:
                    journal["active_step"] = "smoke:py_compile"
                    _save_journal(journal)
                    smoke = subprocess.run(
                        [sys.executable, "-m", "py_compile"] + smoke_files[:50],
                        cwd=BASE, capture_output=True, text=True, encoding="utf-8", errors="replace",
                        timeout=120, shell=False, env={**os.environ, "CI": "1", "GIT_TERMINAL_PROMPT": "0"},
                    )
                    if smoke.returncode != 0:
                        raise UpdateError(
                            "post-merge smoke (py_compile): " + ((smoke.stderr or "") + (smoke.stdout or ""))[-800:],
                            "post_merge_smoke_failed",
                        )
                journal["state"] = "CODE_UPDATED"
                journal.pop("active_step", None)
                _save_journal(journal)
                return {"success": True, "journal": journal}
            except Exception as exc:
                # A failed command can still have changed HEAD or the worktree.
                # Preserve the intent and let recover inspect the actual repository.
                journal["state"] = "RECOVERY_REQUIRED"
                journal.pop("active_step", None)
                journal["error_code"] = exc.code if isinstance(exc, UpdateError) else "internal_error"
                journal["error"] = str(exc)[:3000]
                _save_journal(journal)
                raise

    def prepare(self, operation_id):
        with _LOCK, _process_lock(), _repo_lock():
            journal = _load_journal()
            if journal.get("id") != operation_id or (journal.get("state") != "CODE_UPDATED" and not (journal.get("state") == "UPDATE_NEEDS_REPAIR" and journal.get("local_changes_restored") is True)):
                raise UpdateError("Шаг 2 ещё не завершён или операция устарела.", "invalid_state")
            if _git_ok(["rev-parse", "HEAD"]) != journal.get("remote_head") or _git_operation_in_progress() or _git_ok(["ls-files", "-u"]):
                raise UpdateError("HEAD или состояние Git изменилось; подготовка остановлена.", "head_unknown", 423)
            journal["state"] = "RESTORING"
            journal["active_step"] = "restore"
            _save_journal(journal)
            try:
                if journal.get("backup_ref") and not journal.get("local_changes_restored"):
                    if _worktree_status():
                        raise UpdateError(
                            "После обновления появились новые локальные изменения. "
                            "Автоматическое восстановление остановлено, резервная копия сохранена.",
                            "restore_worktree_dirty",
                        )
                    _ensure_backup_ref(journal)
                    restore = _restore_local_changes(
                        journal["backup_ref"], journal.get("old_head"),
                        journal.get("new_head") or journal.get("remote_head"),
                    )
                    if not restore["ok"]:
                        raise UpdateError(
                            "Не удалось восстановить локальные изменения без конфликтов. "
                            "Резервная копия сохранена: %s. %s" %
                            (journal["backup_ref"], restore.get("error", "")),
                            "restore_conflict",
                        )
                    journal["local_changes_restored"] = True
                    journal["restore_mode"] = restore["mode"]
                    if restore["conflicts"]:
                        journal["restore_conflicts"] = restore["conflicts"]
                    _save_journal(journal)
                else:
                    journal["local_changes_restored"] = True
                    _save_journal(journal)

                _unpark_files(journal)
                journal["state"] = "PREPARING"
                journal["active_step"] = "environment"
                _save_journal(journal)
                summary = journal.get("change_summary") or {}
                commands = []
                if summary.get("requirements_changed"):
                    commands.append(("python", [sys.executable, "-m", "pip", "install", "-r", "requirements.txt"]))
                if summary.get("npm_lock_changed"):
                    npm = "npm.cmd" if os.name == "nt" else "npm"
                    commands.append(("npm", [npm, "ci", "--no-audit", "--no-fund"]))
                if summary.get("frontend_changed"):
                    npm = "npm.cmd" if os.name == "nt" else "npm"
                    commands.append(("frontend_build", [npm, "run", "build"]))
                results = list(journal.get("environment_steps") or [])
                for label, argv in commands:
                    if any(item.get("step") == label and item.get("ok") for item in results):
                        continue
                    journal["active_step"] = label
                    _save_journal(journal)
                    try:
                        proc = _run_environment_step(label, argv)
                        step_result = {
                            "step": label, "ok": proc.returncode == 0,
                            "code": proc.returncode,
                            "at": _now(),
                            "diagnostic": next((code for code in ("EPERM", "EBUSY", "ERESOLVE", "ENOSPC", "ETIMEDOUT", "EACCES") if code in ((proc.stderr or "") + (proc.stdout or "")).upper()), None) if proc.returncode else None,
                            "stdout": (proc.stdout or "")[-8000:],
                            "stderr": (proc.stderr or "")[-8000:],
                        }
                        results = [item for item in results if item.get("step") != label] + [step_result]
                        journal["environment_steps"] = results
                        _save_journal(journal)
                        if proc.returncode != 0:
                            if label == "npm" and any(code in ((proc.stderr or "") + (proc.stdout or "")).upper() for code in ("EPERM", "EBUSY")):
                                raise UpdateError("npm: файлы заблокированы. Путь исправления: закройте старый Vite/watchdog, приостановите MEGA и повторите подготовку окружения. Git backup сохранён.", "npm_files_locked", 423)
                            raise UpdateError("%s завершился с кодом %s" % (label, proc.returncode), "environment_failed")
                    except subprocess.TimeoutExpired:
                        results = [item for item in results if item.get("step") != label] + [
                            {"step": label, "ok": False, "code": -1, "stdout": "", "stderr": "timeout"}
                        ]
                        journal["environment_steps"] = results
                        _save_journal(journal)
                        raise UpdateError("%s: превышено время ожидания" % label, "environment_timeout", 504)
                    except OSError as exc:
                        results = [item for item in results if item.get("step") != label] + [
                            {"step": label, "ok": False, "code": -1, "stdout": "", "stderr": str(exc)[:2000]}
                        ]
                        journal["environment_steps"] = results
                        _save_journal(journal)
                        raise UpdateError("%s: не удалось запустить команду: %s" % (label, exc), "environment_launch_failed", 503)
                journal["environment_steps"] = results
                journal["frontend_facts"] = _frontend_facts()
                journal["frontend_fingerprint"] = journal["frontend_facts"].get("fingerprint")
                journal.pop("error", None)
                journal.pop("error_code", None)
                journal.pop("active_step", None)
                journal["restart_required"] = bool(summary.get("python_changed") or summary.get("requirements_changed") or summary.get("frontend_changed"))
                if journal["restart_required"]:
                    journal["target_version"] = _target_version(journal["remote_head"])
                    journal["process_pid"] = os.getpid()
                    journal["state"] = "RESTART_REQUIRED"
                else:
                    journal["state"] = "COMPLETED"
                _save_journal(journal)
                if journal["state"] == "COMPLETED":
                    _archive_terminal(journal)
                return {"success": True, "journal": journal}
            except Exception as exc:
                journal["state"] = "UPDATE_NEEDS_REPAIR"
                journal.pop("active_step", None)
                journal["error_code"] = exc.code if isinstance(exc, UpdateError) else "internal_error"
                journal["error"] = str(exc)[:3000]
                _save_journal(journal)
                raise

    def recover(self, operation_id, manual_confirmation=False, discard_backup=False):
        """Повторная попытка или подтверждение ручного восстановления локальных изменений."""
        with _LOCK, _process_lock(), _repo_lock():
            journal = _load_journal()
            if journal.get("id") != operation_id or journal.get("state") not in (
                "APPLYING", "RECOVERY_REQUIRED", "UPDATE_NEEDS_REPAIR", "RESTORING", "PREPARING",
                "RESTART_REQUIRED",
            ):
                raise UpdateError("Нет операции, требующей восстановления.", "invalid_state")
            current_head = _git_ok(["rev-parse", "HEAD"])
            remote_head = journal.get("remote_head")
            # HEAD may legitimately be AHEAD of the journal's remote_head: after a crash the
            # repo can be fast-forwarded manually (git pull/merge) past remote_head.
            head_past_remote = bool(remote_head) and _run_git(["merge-base", "--is-ancestor", remote_head, current_head])["ok"]
            if current_head not in (journal.get("old_head"), remote_head) and not head_past_remote:
                if discard_backup and journal.get("backup_ref"):
                    # escape hatch: владелец решил принять текущее состояние; backup_ref оставляем в journal для аудита
                    journal["state"] = "FAILED"
                    journal["error"] = "Восстановление отменено владельцем (discard_backup); backup_ref %s сохранён в журнале." % journal.get("backup_ref")
                    journal["error_code"] = "recovery_discarded"
                    _save_journal(journal)
                    return {"success": True, "discarded": True, "journal": journal}
                if not journal.get("backup_ref"):
                    # Операция не дошла до применения (нет backup): HEAD ушёл дальше через внешние merge.
                    # Она устарела — снимаем в FAILED, чтобы не блокировать обновления.
                    journal["state"] = "FAILED"
                    journal["error"] = "Операция устарела: HEAD (%s) не совпадает с old/remote; внешний merge прошёл мимо." % current_head[:12]
                    journal["error_code"] = "operation_superseded"
                    _save_journal(journal)
                    return {"success": True, "superseded": True, "journal": journal}
                raise UpdateError("HEAD неизвестен; восстановление остановлено.", "head_unknown", 423)
            if _git_operation_in_progress() or _git_ok(["ls-files", "-u"]):
                raise UpdateError("Сначала разрешите Git-конфликты.", "git_conflict", 423)
            backup_ref = journal.get("backup_ref")
            if not backup_ref:
                current_head = _git_ok(["rev-parse", "HEAD"])
                if current_head == journal.get("remote_head") or head_past_remote:
                    journal["new_head"] = current_head
                    journal["change_summary"] = journal.get("change_summary") or _read_update_diff(journal["old_head"], current_head)
                    journal["state"] = "CODE_UPDATED"
                elif current_head == journal.get("old_head") and _status_fingerprint() == journal.get("status_fingerprint"):
                    journal["state"] = "FAILED"
                else:
                    raise UpdateError("HEAD не совпадает ни с исходной, ни с целевой версией. Нужна ручная диагностика.", "head_unknown", 423)
                journal.pop("error", None)
                _save_journal(journal)
                return {"success": True, "journal": journal}
            if not journal.get("backup_oid"):
                # Ищем запись по уникальному сообщению в reflog: после аварии пользователь
                # мог создать ещё один stash, поэтому refs/stash указывает уже не на наш.
                found = _find_stash_oid(journal.get("backup_message", ""))
                if not found:
                    current_head = _git_ok(["rev-parse", "HEAD"])
                    if current_head == journal.get("old_head") and _status_fingerprint() == journal.get("status_fingerprint"):
                        journal["state"] = "FAILED"
                        journal.pop("backup_ref", None)
                        journal.pop("backup_message", None)
                        journal["error"] = "Резервный stash не был создан; исходные локальные файлы остались в рабочем дереве."
                        _unpark_files(journal)
                        _save_journal(journal)
                        return {"success": True, "journal": journal}
                    journal["state"] = "RECOVERY_REQUIRED"
                    journal["error"] = "Backup stash не найден в reflog, хотя рабочее дерево уже очищено или HEAD изменён. Автоматические действия остановлены; требуется ручная Git-диагностика."
                    _save_journal(journal)
                    raise UpdateError(journal["error"], "backup_lost", 423)
                journal["backup_oid"] = found
                _save_journal(journal)
            _ensure_backup_ref(journal)
            if not journal.get("backup_bundle"):
                journal["backup_bundle"] = _create_backup_bundle(
                    journal["id"], backup_ref, journal["backup_oid"]
                )
            journal["backup_verified"] = True
            _save_journal(journal)
            if manual_confirmation:
                journal["local_changes_restored"] = True
                journal["manual_recovery_ack"] = True
            elif not journal.get("local_changes_restored"):
                if _worktree_status():
                    raise UpdateError(
                        "Рабочее дерево содержит конфликт или новые изменения. Разрешите конфликт вручную, "
                        "затем подтвердите ручное восстановление отдельной кнопкой. Backup сохранён.",
                        "working_tree_dirty",
                    )
                restore = _restore_local_changes(backup_ref, journal.get("old_head"), journal.get("remote_head"))
                if not restore["ok"]:
                    journal["state"] = "RECOVERY_REQUIRED"
                    journal["error"] = restore.get("error", "")[:3000]
                    _save_journal(journal)
                    raise UpdateError(journal["error"], "restore_conflict")
                journal["local_changes_restored"] = True
                journal["restore_mode"] = restore["mode"]
                if restore["conflicts"]:
                    journal["restore_conflicts"] = restore["conflicts"]
            current_head = _git_ok(["rev-parse", "HEAD"])
            if current_head == journal.get("remote_head") or head_past_remote:
                journal["new_head"] = current_head
                journal["change_summary"] = _read_update_diff(journal["old_head"], current_head)
                journal["state"] = "CODE_UPDATED"
            elif current_head == journal.get("old_head"):
                journal["state"] = "FAILED"
            else:
                raise UpdateError("HEAD изменился при восстановлении.", "head_unknown", 423)
            _unpark_files(journal)
            journal.pop("error", None)
            _save_journal(journal)
            return {"success": True, "journal": journal}


manager = UpdateManager()
