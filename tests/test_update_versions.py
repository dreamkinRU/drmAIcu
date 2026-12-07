import importlib
import json
import time
import urllib.error

import pytest

updater = importlib.import_module("core.updater.manager")

FRONTEND = {"built": True, "index_path": "dist/index.html", "fingerprint": "ab" * 32, "assets": 3, "updated_at": "2026-11-28T10:00:00+00:00"}

_REAL_OPEN_PRS = updater._open_prs


@pytest.fixture(autouse=True)
def _reset_pr_module_caches():
    updater._CHECKS_CACHE.clear()
    updater._VERSIONS_SNAPSHOT.update({"data": None, "ts": 0.0, "busy": False, "rev": 0})
    yield
    updater._CHECKS_CACHE.clear()
    updater._VERSIONS_SNAPSHOT.update({"data": None, "ts": 0.0, "busy": False, "rev": 0})


@pytest.fixture(autouse=True)
def _stub_open_prs(monkeypatch):
    monkeypatch.setattr(updater, "_open_prs", lambda force=False: [])
    monkeypatch.setattr(updater, "_PR_CACHE", {"ts": 0.0, "busy": False, "data": []})


def test_versions_independent_of_journal(monkeypatch):
    def git(args):
        return {"HEAD": "local", "refs/remotes/origin/main": "remote"}[args[-1]]
    monkeypatch.setattr(updater, "_git_ok", git)
    monkeypatch.setattr(updater, "_version_or_none", lambda head: {"local": "3.19.8", "remote": "3.19.9"}[head])
    monkeypatch.setattr(updater, "_frontend_facts", lambda: dict(FRONTEND))
    monkeypatch.setattr(updater, "_unpushed_commits", lambda: None)
    monkeypatch.setattr(updater, "_behind_commits", lambda: None)
    def forbidden():
        raise AssertionError("must not read journal")
    monkeypatch.setattr(updater, "_load_journal", forbidden)
    monkeypatch.setattr(updater, "_LAST_PR_CACHE", {})
    import os
    assert updater.manager.versions()["versions"] == {
        # running выводится из git HEAD (как installed), а не из version.py на диске процесса
        "running": "3.19.8", "installed": "3.19.8", "cached_remote": "3.19.9", "frontend": FRONTEND,
        "unpushed": None,
        "behind": None,
        "open_prs": [], "open_prs_error": None, "open_prs_age_sec": None, "merged_prs": [], "branches": [],
        "dirty_count": None,
        "process": {"pid": os.getpid()},
        "dates": {"running": None, "installed": None, "cached_remote": None},
        # mock-git возвращает "local"/"remote" без PR-паттернов -> None (UI покажет #manual)
        "last_pr": {"installed": None, "remote": None}}


def test_versions_dates_from_commit_times(monkeypatch):
    def git(args):
        if args[0] == "log":
            return {"HEAD": "2026-11-30T12:00:00+00:00", "refs/remotes/origin/main": "2026-12-01T09:30:00+00:00"}[args[-1]]
        return {"HEAD": "local", "refs/remotes/origin/main": "remote"}[args[-1]]
    monkeypatch.setattr(updater, "_git_ok", git)
    monkeypatch.setattr(updater, "_version_or_none", lambda head: {"local": "4.0.1", "remote": "4.0.2"}[head])
    monkeypatch.setattr(updater, "_frontend_facts", lambda: dict(FRONTEND))
    monkeypatch.setattr(updater, "_unpushed_commits", lambda: None)
    versions = updater.manager.versions()["versions"]
    assert versions["dates"] == {
        "running": "2026-11-30T12:00:00+00:00",
        "installed": "2026-11-30T12:00:00+00:00",
        "cached_remote": "2026-12-01T09:30:00+00:00",
    }


def test_versions_missing_remote(monkeypatch):
    def git(args):
        if args[-1] != "HEAD":
            raise updater.UpdateError("missing ref")
        return "local"
    monkeypatch.setattr(updater, "_git_ok", git)
    monkeypatch.setattr(updater, "_version_or_none", lambda head: "3.19.8")
    monkeypatch.setattr(updater, "_frontend_facts", lambda: {"built": False, "index_path": "dist/index.html", "fingerprint": None, "assets": 0, "updated_at": None})
    monkeypatch.setattr(updater, "_unpushed_commits", lambda: None)
    result = updater.manager.versions()["versions"]
    assert result["installed"] == "3.19.8"
    assert result["cached_remote"] is None
    assert result["frontend"]["built"] is False
    assert result["dates"] == {"running": None, "installed": None, "cached_remote": None}


def _reset_remote_refresh(monkeypatch):
    monkeypatch.setattr(updater, "_REMOTE_REFRESH", {"ts": 0.0, "busy": False})
    monkeypatch.setattr(updater, "_github_head_sha", lambda remote_branch: None)  # пробник недоступен -> fallback ls-remote
    monkeypatch.setattr(updater, "_branch_and_upstream", lambda: ("main", "origin/main", "origin", "main"))
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote: None)
    monkeypatch.setattr(updater, "_ref_commit_date", lambda ref: None)
    monkeypatch.setattr(updater, "_frontend_facts", lambda: dict(FRONTEND))
    monkeypatch.setattr(updater, "_unpushed_commits", lambda: None)


def test_versions_refresh_fetches_when_remote_head_moved(monkeypatch):
    _reset_remote_refresh(monkeypatch)
    calls = []
    state = {"fetched": False}
    def git(args, timeout=30):
        calls.append(list(args))
        if args[0] == "ls-remote":
            return "newsha\trefs/heads/main"
        if args[0] == "fetch":
            state["fetched"] = True
            return ""
        if args[:2] == ["rev-parse", "--verify"] and args[-1] == "refs/remotes/origin/main":
            return "newsha" if state["fetched"] else "oldsha"
        if args[:2] == ["rev-parse", "--verify"] and args[-1] == "HEAD":
            return "local"
        raise updater.UpdateError("unexpected %s" % args, "git_failed", 409)
    monkeypatch.setattr(updater, "_git_ok", git)
    monkeypatch.setattr(updater, "_version_or_none", lambda head: {"local": "4.1.0", "oldsha": "4.1.0", "newsha": "4.1.1"}[head])
    v = updater.manager.versions(refresh_remote=True)["versions"]
    assert v["installed"] == "4.1.0"
    assert v["cached_remote"] == "4.1.1"
    assert any(c[0] == "fetch" for c in calls)


def test_versions_refresh_skips_fetch_when_remote_unchanged(monkeypatch):
    _reset_remote_refresh(monkeypatch)
    calls = []
    def git(args, timeout=30):
        calls.append(list(args))
        if args[0] == "ls-remote":
            return "same\trefs/heads/main"
        if args[:2] == ["rev-parse", "--verify"]:
            return "same"
        raise updater.UpdateError("unexpected %s" % args, "git_failed", 409)
    monkeypatch.setattr(updater, "_git_ok", git)
    monkeypatch.setattr(updater, "_version_or_none", lambda head: "4.1.0")
    v = updater.manager.versions(refresh_remote=True)["versions"]
    assert v["cached_remote"] == "4.1.0"
    assert not any(c[0] == "fetch" for c in calls)


def test_versions_refresh_offline_keeps_cached_remote(monkeypatch):
    _reset_remote_refresh(monkeypatch)
    def git(args, timeout=30):
        if args[0] == "ls-remote":
            raise updater.UpdateError("offline", "git_failed", 409)
        if args[:2] == ["rev-parse", "--verify"] and args[-1] == "HEAD":
            return "local"
        if args[:2] == ["rev-parse", "--verify"]:
            return "oldsha"
        raise updater.UpdateError("unexpected %s" % args, "git_failed", 409)
    monkeypatch.setattr(updater, "_git_ok", git)
    monkeypatch.setattr(updater, "_version_or_none", lambda head: {"local": "4.1.0", "oldsha": "4.1.0"}[head])
    v = updater.manager.versions(refresh_remote=True)["versions"]
    assert v["success"] if "success" in v else True
    assert v["installed"] == "4.1.0"
    assert v["cached_remote"] == "4.1.0"


def test_versions_default_no_network(monkeypatch):
    def git(args, timeout=30):
        if args[0] == "ls-remote":
            raise AssertionError("default versions() must not hit network")
        return {"HEAD": "local", "refs/remotes/origin/main": "remote"}[args[-1]]
    monkeypatch.setattr(updater, "_git_ok", git)
    monkeypatch.setattr(updater, "_version_or_none", lambda head: {"local": "4.1.0", "remote": "4.1.1"}[head])
    monkeypatch.setattr(updater, "_frontend_facts", lambda: dict(FRONTEND))
    monkeypatch.setattr(updater, "_ref_commit_date", lambda ref: None)
    v = updater.manager.versions()["versions"]
    assert v["cached_remote"] == "4.1.1"


def test_unpushed_commits_parsed_into_versions(monkeypatch):
    monkeypatch.setattr(updater, "_branch_and_upstream", lambda: ("main", "origin/main", "origin", "main"))
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote: None)
    def git(args, timeout=30):
        if args[:2] == ["rev-list", "--count"]:
            return "2"
        if args[:2] == ["rev-list", "--format=%H%x1f%s"]:
            return "a" * 40 + "\x1ffix one\n" + "b" * 40 + "\x1ffix two"
        if args[:2] == ["rev-parse", "--verify"]:
            return "local"
        raise updater.UpdateError("unexpected %s" % args, "git_failed", 409)
    monkeypatch.setattr(updater, "_git_ok", git)
    monkeypatch.setattr(updater, "_version_or_none", lambda head: "4.1.4")
    monkeypatch.setattr(updater, "_frontend_facts", lambda: dict(FRONTEND))
    monkeypatch.setattr(updater, "_ref_commit_date", lambda ref: None)
    v = updater.manager.versions()["versions"]
    assert v["unpushed"]["count"] == 2
    assert v["unpushed"]["commits"][0] == {"sha": "a" * 40, "subject": "fix one"}
    assert v["unpushed"]["commits"][1]["subject"] == "fix two"


def test_merged_prs_applied_flag(monkeypatch):
    updater._MERGED_PR_CACHE["ts"] = 0.0
    updater._MERGED_PR_CACHE["data"] = None
    sha_applied = "a" * 40
    sha_pending = "b" * 40
    log = "%s\x1f2026-12-01T10:00:00+03:00\x1fMerge PR #286: applied\n%s\x1f2026-12-02T11:00:00+03:00\x1fMerge PR #287: pending\n" % (sha_applied, sha_pending)

    def git(args, **kw):
        if args[0] == "log":
            return log
        if args[0] == "merge-base":
            if args[2] == sha_applied:
                return ""
            raise updater.UpdateError("not ancestor")
        raise AssertionError(args)

    monkeypatch.setattr(updater, "_git_ok", git)
    prs = updater._merged_prs()
    assert [p["number"] for p in prs] == [286, 287]
    assert prs[0]["applied"] is True and prs[1]["applied"] is False
    assert prs[0]["date"] == "2026-12-01T10:00:00" and prs[1]["date"] == "2026-12-02T11:00:00"


def test_dirty_count(monkeypatch):
    monkeypatch.setattr(updater, "_git_ok", lambda args, **kw: " M file1\n?? file2\n" if args[0] == "status" else "")
    assert updater._dirty_count() == 2
    monkeypatch.setattr(updater, "_git_ok", lambda args, **kw: (_ for _ in ()).throw(updater.UpdateError("no git")))
    assert updater._dirty_count() is None


def test_unpushed_none_on_error(monkeypatch):
    def boom():
        raise updater.UpdateError("no upstream", "upstream_invalid")
    monkeypatch.setattr(updater, "_branch_and_upstream", boom)
    assert updater._unpushed_commits() is None


def _push_git(calls, lr="1\t0", dirty=""):
    def git(args, timeout=30):
        calls.append(list(args))
        if args[:3] == ["rev-list", "--left-right", "--count"]:
            return lr
        if args[0] == "status":
            return dirty
        if args[0] in ("push", "fetch", "pull"):
            return ""
        return "c" * 40
    return git


def test_push_main_pushes_when_ahead(monkeypatch):
    monkeypatch.setattr(updater, "_branch_and_upstream", lambda: ("main", "origin/main", "origin", "main"))
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote: None)
    calls = []
    monkeypatch.setattr(updater, "_git_ok", _push_git(calls, lr="1\t0"))
    res = updater.manager.push_main()
    assert res["success"] is True and res["pushed"] is True and res["count"] == 1 and res["mode"] == "push"
    assert any(c[0] == "push" and c[1] == "origin" and c[2] == "main:main" for c in calls)


def test_push_main_nothing_to_push(monkeypatch):
    monkeypatch.setattr(updater, "_branch_and_upstream", lambda: ("main", "origin/main", "origin", "main"))
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote: None)
    calls = []
    monkeypatch.setattr(updater, "_git_ok", _push_git(calls, lr="0\t0"))
    res = updater.manager.push_main()
    assert res["pushed"] is False


def test_push_main_push_mode_refuses_when_behind(monkeypatch):
    monkeypatch.setattr(updater, "_branch_and_upstream", lambda: ("main", "origin/main", "origin", "main"))
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote: None)
    monkeypatch.setattr(updater, "_git_ok", _push_git([], lr="1\t2"))
    try:
        updater.manager.push_main("push")
        raise AssertionError("must refuse behind")
    except updater.UpdateError as exc:
        assert exc.code == "behind_remote" and exc.details["behind"] == 2


def test_push_main_rebase_mode_pulls_and_pushes(monkeypatch):
    monkeypatch.setattr(updater, "_branch_and_upstream", lambda: ("main", "origin/main", "origin", "main"))
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote: None)
    calls = []
    monkeypatch.setattr(updater, "_git_ok", _push_git(calls, lr="1\t2"))
    res = updater.manager.push_main("rebase")
    assert res["success"] and res["pushed"] and res["rebased"] is True
    assert any(c[:3] == ["pull", "--rebase", "origin"] for c in calls)
    assert any(c[0] == "push" for c in calls)


def test_push_main_rebase_refuses_dirty(monkeypatch):
    monkeypatch.setattr(updater, "_branch_and_upstream", lambda: ("main", "origin/main", "origin", "main"))
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote: None)
    monkeypatch.setattr(updater, "_git_ok", _push_git([], lr="1\t2", dirty=" M version.py"))
    try:
        updater.manager.push_main("rebase")
        raise AssertionError("must refuse dirty")
    except updater.UpdateError as exc:
        assert exc.code == "dirty_worktree"


def test_push_main_lease_mode_force_with_lease(monkeypatch):
    monkeypatch.setattr(updater, "_branch_and_upstream", lambda: ("main", "origin/main", "origin", "main"))
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote: None)
    calls = []
    monkeypatch.setattr(updater, "_git_ok", _push_git(calls, lr="2\t1"))
    res = updater.manager.push_main("lease")
    assert res["success"] and res["pushed"] and res["force"] is True
    assert any(c[:2] == ["push", "--force-with-lease"] for c in calls)


def test_push_main_invalid_mode(monkeypatch):
    try:
        updater.manager.push_main("rm-rf")
        raise AssertionError("must refuse bad mode")
    except updater.UpdateError as exc:
        assert exc.code == "invalid_push_mode" and exc.status == 422


def test_push_main_refuses_non_main_branch(monkeypatch):
    monkeypatch.setattr(updater, "_branch_and_upstream", lambda: ("vibe/x", "origin/x", "origin", "x"))
    try:
        updater.manager.push_main()
        raise AssertionError("must refuse non-main")
    except updater.UpdateError as exc:
        assert exc.code == "not_main_branch"


def test_open_prs_in_versions_payload(monkeypatch):
    prs = [{"number": 9, "title": "x", "head": "h", "url": "u", "sha": None, "checks": "green", "checks_list": []}]
    monkeypatch.setattr(updater, "_open_prs", lambda force=False: prs)
    def git(args, timeout=30):
        return {"HEAD": "local", "refs/remotes/origin/main": "remote"}[args[-1]]
    monkeypatch.setattr(updater, "_git_ok", git)
    monkeypatch.setattr(updater, "_version_or_none", lambda head: "4.1.5")
    monkeypatch.setattr(updater, "_frontend_facts", lambda: dict(FRONTEND))
    monkeypatch.setattr(updater, "_ref_commit_date", lambda ref: None)
    monkeypatch.setattr(updater, "_unpushed_commits", lambda: None)
    v = updater.manager.versions()["versions"]
    assert v["open_prs"] == prs


def test_pr_status_from_checks_mapping():
    assert updater._pr_status_from_checks([]) == "none"
    assert updater._pr_status_from_checks([("a", "success"), ("b", "neutral")]) == "green"
    assert updater._pr_status_from_checks([("a", "success"), ("b", "failure")]) == "red"
    assert updater._pr_status_from_checks([("a", "pending")]) == "pending"


def test_prs_via_gh_parses(monkeypatch):
    def gh(args, timeout=20):
        if args[0] == "pr" and args[1] == "list":
            return '[{"number": 7, "title": "t", "headRefName": "b", "url": "u", "headRefOid": "' + "c" * 40 + '"}]'
        if args[1] == "checks":
            return '[{"name": "ci", "bucket": "success"}]'
        return None
    monkeypatch.setattr(updater, "_gh_run", gh)
    prs = updater._prs_via_gh()
    assert prs and prs[0]["number"] == 7 and prs[0]["checks"] == "green" and prs[0]["sha"] == "c" * 40


def test_open_prs_throttled_cache(monkeypatch):
    monkeypatch.setattr(updater, "_open_prs", _REAL_OPEN_PRS)
    calls = []
    monkeypatch.setattr(updater, "_PR_CACHE", {"ts": 0.0, "busy": False, "data": None})
    monkeypatch.setattr(updater, "_list_open_prs", lambda: calls.append(1) or [{"number": 1}])
    first = updater._open_prs()
    second = updater._open_prs()
    forced = updater._open_prs(force=True)
    assert first == second == forced == [{"number": 1}]
    assert len(calls) == 2


def test_open_prs_failure_returns_empty_and_caches(monkeypatch):
    monkeypatch.setattr(updater, "_open_prs", _REAL_OPEN_PRS)
    monkeypatch.setattr(updater, "_PR_CACHE", {"ts": 0.0, "busy": False, "data": None})
    calls = []
    def boom():
        calls.append(1)
        return None
    monkeypatch.setattr(updater, "_list_open_prs", boom)
    assert updater._open_prs() == []
    assert updater._open_prs() == []
    assert len(calls) == 1


def test_pr_min_interval_is_short_enough_for_live_panel():
    assert updater._PR_MIN_INTERVAL <= 30.0


def test_open_prs_error_recorded_then_cleared(monkeypatch):
    monkeypatch.setattr(updater, "_open_prs", _REAL_OPEN_PRS)
    monkeypatch.setattr(updater, "_PR_CACHE", {"ts": 0.0, "busy": False, "data": None})
    monkeypatch.setattr(updater, "_prs_via_gh", lambda: None)
    def api_boom():
        raise RuntimeError("api down")
    monkeypatch.setattr(updater, "_prs_via_api", api_boom)
    assert updater._open_prs(force=True) == []
    meta = updater._open_prs_meta()
    assert meta["error"] and "api down" in meta["error"]
    assert meta["source"] is None
    monkeypatch.setattr(updater, "_prs_via_api", lambda: [{"number": 5}])
    assert updater._open_prs(force=True) == [{"number": 5}]
    meta = updater._open_prs_meta()
    assert meta["error"] is None and meta["source"] == "api" and meta["age_sec"] is not None


def test_versions_force_prs_bypasses_ttl(monkeypatch):
    monkeypatch.setattr(updater, "_open_prs", _REAL_OPEN_PRS)
    monkeypatch.setattr(updater, "_PR_CACHE", {"ts": time.monotonic(), "busy": False, "data": [{"number": 1}]})
    calls = []
    monkeypatch.setattr(updater, "_list_open_prs", lambda: calls.append(1) or [{"number": 2}])
    def git(args, timeout=30):
        return {"HEAD": "local", "refs/remotes/origin/main": "remote"}[args[-1]]
    monkeypatch.setattr(updater, "_git_ok", git)
    monkeypatch.setattr(updater, "_version_or_none", lambda head: "4.1.5")
    monkeypatch.setattr(updater, "_frontend_facts", lambda: dict(FRONTEND))
    monkeypatch.setattr(updater, "_ref_commit_date", lambda ref: None)
    monkeypatch.setattr(updater, "_unpushed_commits", lambda: None)
    v = updater.manager.versions(force_prs=True)["versions"]
    assert v["open_prs"] == [{"number": 2}]
    assert len(calls) == 1
    v2 = updater.manager.versions()["versions"]
    assert v2["open_prs"] == [{"number": 2}]
    assert len(calls) == 1
    assert v["open_prs_error"] is None and v["open_prs_age_sec"] is not None


def _merge_pr_stubs(monkeypatch, prs):
    monkeypatch.setattr(updater, "_branch_and_upstream", lambda: ("main", "origin/main", "origin", "main"))
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote: None)
    monkeypatch.setattr(updater, "_open_prs", lambda force=False: prs)
    calls = []
    def git(args, timeout=30):
        calls.append(list(args))
        if args[:2] == ["status", "--porcelain"]:
            return ""
        if args[:2] == ["rev-parse", "FETCH_HEAD"]:
            return "a" * 40
        return ""
    monkeypatch.setattr(updater, "_git_ok", git)
    return calls


GREEN_PR = {"number": 225, "title": "feat x", "head": "vibe/x", "url": "u", "sha": "a" * 40, "checks": "green", "checks_list": []}


def test_merge_pr_happy_path(monkeypatch):
    calls = _merge_pr_stubs(monkeypatch, [GREEN_PR])
    res = updater.manager.merge_pr(225)
    assert res["success"] is True and res["merged"] is True and res["pushed"] is True and res["number"] == 225
    assert any(c[:4] == ["fetch", "--no-tags", "origin", "pull/225/head"] for c in calls)
    assert any(c[:2] == ["merge", "--no-ff"] and "FETCH_HEAD" in c for c in calls)
    assert any(c[0] == "push" and c[1] == "origin" and c[2] == "main:main" for c in calls)


def test_merge_pr_rebuilds_frontend_on_frontend_change(monkeypatch):
    _merge_pr_stubs(monkeypatch, [GREEN_PR])
    summary = {"files": ["src/x.ts"], "python_changed": False, "requirements_changed": False, "npm_lock_changed": False, "frontend_changed": True}
    monkeypatch.setattr(updater, "_read_update_diff", lambda old, new: summary)
    built = []

    class Proc:
        returncode = 0
        stdout = ""
        stderr = ""

    def run_step(label, argv):
        built.append((label, list(argv)))
        return Proc()

    monkeypatch.setattr(updater, "_run_environment_step", run_step)
    monkeypatch.setattr(updater, "_frontend_facts", lambda: {"fingerprint": "fp123"})
    res = updater.manager.merge_pr(225)
    assert res["success"] is True and res["merged"] is True and res["pushed"] is True
    assert res["frontend_rebuilt"] is True
    assert res["frontend_fingerprint"] == "fp123"
    assert res["restart_required"] is False
    assert res["change_summary"]["frontend_changed"] is True
    assert built and built[0][0] == "frontend_build" and built[0][1][-1] == "build"


def test_merge_pr_skips_build_and_marks_restart_on_backend_change(monkeypatch):
    _merge_pr_stubs(monkeypatch, [GREEN_PR])
    summary = {"files": ["api/x.py"], "python_changed": True, "requirements_changed": False, "npm_lock_changed": False, "frontend_changed": False}
    monkeypatch.setattr(updater, "_read_update_diff", lambda old, new: summary)

    def boom(label, argv):
        raise AssertionError("build must not run for backend-only change")

    monkeypatch.setattr(updater, "_run_environment_step", boom)
    res = updater.manager.merge_pr(225)
    assert res["success"] is True
    assert res["frontend_rebuilt"] is None
    assert res["restart_required"] is True


def test_merge_pr_build_failure_does_not_fail_merge(monkeypatch):
    _merge_pr_stubs(monkeypatch, [GREEN_PR])
    summary = {"files": ["src/x.ts"], "python_changed": False, "requirements_changed": False, "npm_lock_changed": False, "frontend_changed": True}
    monkeypatch.setattr(updater, "_read_update_diff", lambda old, new: summary)

    class Proc:
        returncode = 1
        stdout = "out"
        stderr = "EPERM locked"

    monkeypatch.setattr(updater, "_run_environment_step", lambda label, argv: Proc())
    res = updater.manager.merge_pr(225)
    assert res["success"] is True and res["merged"] is True and res["pushed"] is True
    assert res["frontend_rebuilt"] is False
    assert "EPERM" in res["frontend_build_error"]


def test_merge_pr_rejects_non_green(monkeypatch):
    pr = dict(GREEN_PR, checks="red")
    _merge_pr_stubs(monkeypatch, [pr])
    with pytest.raises(updater.UpdateError) as exc:
        updater.manager.merge_pr(225)
    assert exc.value.code == "pr_checks_not_green"


def test_merge_pr_force_removed_signature():
    # force-параметра больше нет: merge без проверок невозможен
    with pytest.raises(TypeError):
        updater.manager.merge_pr(225, force=True)


def test_merge_pr_force_removed_still_rejects_dirty_tree(monkeypatch):
    monkeypatch.setattr(updater, "_branch_and_upstream", lambda: ("main", "origin/main", "origin", "main"))
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote: None)
    monkeypatch.setattr(updater, "_git_ok", lambda args, timeout=30: " M file.py" if args[:2] == ["status", "--porcelain"] else "")
    with pytest.raises(updater.UpdateError) as exc:
        updater.manager.merge_pr(225)
    assert exc.value.code == "dirty_worktree"


def test_merge_pr_result_not_marked_forced(monkeypatch):
    _merge_pr_stubs(monkeypatch, [GREEN_PR])
    res = updater.manager.merge_pr(225)
    assert "forced" not in res


def test_update_pr_branch_rebases_and_reruns(monkeypatch):
    monkeypatch.setattr(updater, "_gh_run", lambda args, timeout=30: '{"headRefName": "vibe/x", "state": "OPEN"}' if args[:2] == ["pr", "view"] else "[]")
    monkeypatch.setattr(updater, "_rebase_pr_onto_main", lambda remote, number, head_ref: True)
    monkeypatch.setattr(updater, "_rerun_failed_ci_runs", lambda branch: (2, 5))
    res = updater.manager.update_pr_branch(225)
    assert res["success"] is True and res["rebased"] is True and res["rerun"] == 2 and res["runs_found"] == 5
    assert res["branch"] == "vibe/x"


def test_update_pr_branch_rejects_closed_pr(monkeypatch):
    monkeypatch.setattr(updater, "_gh_run", lambda args, timeout=30: '{"headRefName": "vibe/x", "state": "CLOSED"}')
    with pytest.raises(updater.UpdateError) as exc:
        updater.manager.update_pr_branch(225)
    assert exc.value.code == "pr_not_open"


def test_update_pr_branch_invalid_number():
    for bad in (0, -1, "225", True, None):
        with pytest.raises(updater.UpdateError) as exc:
            updater.manager.update_pr_branch(bad)
        assert exc.value.code == "invalid_pr_number"


def test_merge_pr_rejects_unknown(monkeypatch):
    _merge_pr_stubs(monkeypatch, [])
    with pytest.raises(updater.UpdateError) as exc:
        updater.manager.merge_pr(999)
    assert exc.value.code == "pr_not_open"


def test_merge_pr_rejects_dirty_tree(monkeypatch):
    monkeypatch.setattr(updater, "_branch_and_upstream", lambda: ("main", "origin/main", "origin", "main"))
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote: None)
    monkeypatch.setattr(updater, "_git_ok", lambda args, timeout=30: " M file.py" if args[:2] == ["status", "--porcelain"] else "")
    with pytest.raises(updater.UpdateError) as exc:
        updater.manager.merge_pr(225)
    assert exc.value.code == "dirty_worktree"


def test_merge_pr_rejects_non_main_branch(monkeypatch):
    monkeypatch.setattr(updater, "_branch_and_upstream", lambda: ("vibe/x", "origin/x", "origin", "x"))
    with pytest.raises(updater.UpdateError) as exc:
        updater.manager.merge_pr(225)
    assert exc.value.code == "not_main_branch"


def test_merge_pr_rejects_head_mismatch(monkeypatch):
    _merge_pr_stubs(monkeypatch, [GREEN_PR])
    monkeypatch.setattr(updater, "_git_ok", lambda args, timeout=30: "b" * 40 if args[:2] == ["rev-parse", "FETCH_HEAD"] else "")
    with pytest.raises(updater.UpdateError) as exc:
        updater.manager.merge_pr(225)
    assert exc.value.code == "pr_head_mismatch"


def test_merge_pr_invalid_number():
    for bad in (0, -1, "225", True, None, 10 ** 7):
        with pytest.raises(updater.UpdateError) as exc:
            updater.manager.merge_pr(bad)
        assert exc.value.code == "invalid_pr_number"


def test_pr_areas_mapping():
    areas = updater._pr_areas(["main.py", "src/App.tsx", "src/components/layout/Header.tsx", "core/updater/manager.py", "docs/CHANGELOG.md", "package.json"])
    assert areas == ["backend", "design", "docs", "frontend", "updater"]
    assert updater._pr_areas([]) == []
    assert updater._pr_areas(["README.md"]) == ["docs"]


def test_prs_via_gh_parses_dates_and_areas(monkeypatch):
    def gh(args, timeout=20):
        if args[0] == "pr" and args[1] == "list":
            return '[{"number": 7, "title": "t", "headRefName": "b", "url": "u", "headRefOid": "' + "c" * 40 + '"}]'
        if args[1] == "checks":
            return '[{"name": "ci", "bucket": "success"}]'
        if args[1] == "view":
            return '{"createdAt": "2026-11-30T10:00:00Z", "updatedAt": "2026-12-01T12:00:00Z", "files": [{"path": "src/App.tsx"}, {"path": "api/routes_system.py"}]}'
        return None
    monkeypatch.setattr(updater, "_gh_run", gh)
    prs = updater._prs_via_gh()
    pr = prs[0]
    assert pr["created_at"] == "2026-11-30T10:00:00Z" and pr["updated_at"] == "2026-12-01T12:00:00Z"
    assert pr["areas"] == ["backend", "frontend"]



def test_prs_via_gh_checks_call_has_no_limit_flag(monkeypatch):
    # gh pr checks не поддерживает --limit: с ним команда падает (unknown flag),
    # _gh_run молча вернул бы None и checks навсегда остался бы "none" (issue #368-like regression).
    calls = []
    def gh(args, timeout=20):
        calls.append(list(args))
        if args[0] == "pr" and args[1] == "list":
            return '[{"number": 7, "title": "t", "headRefName": "b", "url": "u", "headRefOid": "' + "c" * 40 + '"}]'
        if args[1] == "checks":
            # gh 2.x отдаёт pass/fail/skipping; нормализуем в success/failure/neutral
            return '[{"name": "ci", "bucket": "pass"}, {"name": "lint", "bucket": "fail"}]'
        if args[1] == "view":
            return '{"createdAt": "2026-11-30T10:00:00Z", "updatedAt": "2026-12-01T12:00:00Z", "files": []}'
        return None
    monkeypatch.setattr(updater, "_gh_run", gh)
    prs = updater._prs_via_gh()
    checks_calls = [c for c in calls if c[:2] == ["pr", "checks"]]
    assert checks_calls, "gh pr checks must be called"
    assert all("--limit" not in c for c in checks_calls), "gh pr checks must not use unsupported --limit flag"
    pr = prs[0]
    assert pr["checks"] == "red"  # fail -> failure -> red
    assert {c["bucket"] for c in pr["checks_list"]} == {"success", "failure"}


def test_pr_status_from_checks_bucket_aliases():
    f = updater._pr_status_from_checks
    assert f([]) == "none"
    assert f([("ci", "pass")]) == "green"
    assert f([("ci", "success"), ("lint", "skipping")]) == "green"
    assert f([("ci", "fail")]) == "red"
    assert f([("ci", "failure")]) == "red"
    assert f([("ci", "in_progress")]) == "pending"
    assert f([("ci", "weird-unknown")]) == "pending"


def test_behind_commits_parsed_into_versions(monkeypatch):
    monkeypatch.setattr(updater, "_branch_and_upstream", lambda: ("main", "origin/main", "origin", "main"))
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote: None)
    def git(args, timeout=30):
        if args[:2] == ["rev-list", "--count"] and args[2] == "HEAD..refs/remotes/origin/main":
            return "2"
        if args[:2] == ["rev-list", "--format=%H%x1f%s"] and args[2] == "HEAD..refs/remotes/origin/main":
            return "d" * 40 + "\x1fdocs: update\n" + "e" * 40 + "\x1ffix: mic"
        if args[:2] == ["rev-list", "--count"]:
            return "0"
        if args[:2] == ["rev-parse", "--verify"]:
            return "local"
        raise updater.UpdateError("unexpected %s" % args, "git_failed", 409)
    monkeypatch.setattr(updater, "_git_ok", git)
    monkeypatch.setattr(updater, "_version_or_none", lambda head: "4.1.13")
    monkeypatch.setattr(updater, "_frontend_facts", lambda: dict(FRONTEND))
    monkeypatch.setattr(updater, "_ref_commit_date", lambda ref: None)
    v = updater.manager.versions()["versions"]
    assert v["installed"] == "4.1.13"
    assert v["cached_remote"] == "4.1.13"
    assert v["behind"]["count"] == 2
    assert v["behind"]["commits"][0] == {"sha": "d" * 40, "subject": "docs: update"}
    assert v["behind"]["commits"][1]["subject"] == "fix: mic"


def test_behind_none_on_error(monkeypatch):
    def boom():
        raise updater.UpdateError("no upstream", "upstream_invalid")
    monkeypatch.setattr(updater, "_branch_and_upstream", boom)
    assert updater._behind_commits() is None


def test_merge_pr_allows_no_checks_draft(monkeypatch):
    pr = dict(GREEN_PR, checks="none", draft=True)
    _merge_pr_stubs(monkeypatch, [pr])
    res = updater.manager.merge_pr(225)
    assert res["success"] is True and res["merged"] is True


def test_merge_pr_still_rejects_pending(monkeypatch):
    pr = dict(GREEN_PR, checks="pending")
    _merge_pr_stubs(monkeypatch, [pr])
    with pytest.raises(updater.UpdateError) as exc:
        updater.manager.merge_pr(225)
    assert exc.value.code == "pr_checks_not_green"


def test_pr_entry_has_draft_flag():
    e = updater._pr_entry(1, "t", "h", "u", "a" * 40, [], draft=True)
    assert e["draft"] is True
    e2 = updater._pr_entry(1, "t", "h", "u", "a" * 40, [])
    assert e2["draft"] is False


def test_merged_prs_never_raises_on_unexpected_git(monkeypatch):
    import core.updater.manager as updater

    def boom(args, timeout=30):
        raise AssertionError("unexpected git call: %r" % (args,))

    monkeypatch.setattr(updater, "_git_ok", boom)
    updater._MERGED_PR_CACHE["ts"] = 0.0
    updater._MERGED_PR_CACHE["data"] = None
    assert updater._merged_prs() == []


def test_versions_auto_refresh_does_not_force_pr_fetch(monkeypatch):
    # Авто-опрос versions(refresh_remote=True) не должен пробивать TTL кэша PR:
    # каждое движение origin/main не превращается в лавину gh-вызовов.
    monkeypatch.setattr(updater, "_open_prs", _REAL_OPEN_PRS)
    monkeypatch.setattr(updater, "_PR_CACHE", {"ts": time.monotonic(), "busy": False, "data": [{"number": 1}]})
    calls = []
    monkeypatch.setattr(updater, "_list_open_prs", lambda: calls.append(1) or [{"number": 2}])
    monkeypatch.setattr(updater, "_git_ok", lambda args, timeout=30: "0" * 40)
    monkeypatch.setattr(updater, "_version_or_none", lambda head: "4.1.0")
    monkeypatch.setattr(updater, "_frontend_facts", lambda: dict(FRONTEND))
    monkeypatch.setattr(updater, "_unpushed_commits", lambda: None)
    monkeypatch.setattr(updater, "_behind_commits", lambda: None)
    monkeypatch.setattr(updater, "_ref_commit_date", lambda ref: None)
    monkeypatch.setattr(updater, "_last_pr_for_ref", lambda ref: None)
    monkeypatch.setattr(updater, "_dirty_count", lambda: 0)
    monkeypatch.setattr(updater, "_branches", lambda: [])
    monkeypatch.setattr(updater, "_merged_prs", lambda: [])
    v = updater.manager.versions(refresh_remote=True)["versions"]
    assert v["open_prs"] == [{"number": 1}]
    assert calls == [], "auto-poll must reuse cached PRs within TTL"


def test_prs_via_gh_dates_from_single_list_call(monkeypatch):
    # createdAt/updatedAt/files приходят в том же gh pr list — отдельный
    # "gh pr view" на каждый PR не выполняется (N+1 -> 1).
    calls = []
    def gh(args, timeout=20):
        calls.append(list(args))
        if args[0] == "pr" and args[1] == "list":
            return json.dumps([{
                "number": 7, "title": "t", "headRefName": "b", "url": "u",
                "headRefOid": "c" * 40, "isDraft": False,
                "createdAt": "2026-11-30T10:00:00Z", "updatedAt": "2026-12-01T12:00:00Z",
                "files": [{"path": "src/App.tsx"}, {"path": "api/routes_system.py"}],
            }])
        if args[1] == "checks":
            return '[{"name": "ci", "bucket": "success"}]'
        return None
    monkeypatch.setattr(updater, "_gh_run", gh)
    prs = updater._prs_via_gh()
    pr = prs[0]
    assert pr["created_at"] == "2026-11-30T10:00:00Z" and pr["updated_at"] == "2026-12-01T12:00:00Z"
    assert pr["areas"] == ["backend", "frontend"]
    assert not [c for c in calls if c[:2] == ["pr", "view"]], "gh pr view must not be called when pr list carries dates/files"


def test_checks_cached_per_sha_across_refetches(monkeypatch):
    # Завершённые checks иммутабельны для head SHA: повторный _prs_via_gh в пределах TTL
    # не должен снова вызывать gh pr checks (минус N subprocess'ов за цикл).
    checks_calls = []
    def gh(args, timeout=20):
        calls = list(args)
        if calls[:2] == ["pr", "list"]:
            return json.dumps([{
                "number": 7, "title": "t", "headRefName": "b", "url": "u",
                "headRefOid": "d" * 40, "isDraft": False,
                "createdAt": "2026-11-30T10:00:00Z", "updatedAt": "2026-12-01T12:00:00Z",
                "files": [],
            }])
        if calls[:2] == ["pr", "checks"]:
            checks_calls.append(1)
            return '[{"name": "ci", "bucket": "success"}]'
        return None
    monkeypatch.setattr(updater, "_gh_run", gh)
    first = updater._prs_via_gh()
    second = updater._prs_via_gh()
    assert first[0]["checks"] == "green" and second[0]["checks"] == "green"
    assert len(checks_calls) == 1


def test_force_prs_invalidates_checks_cache(monkeypatch):
    monkeypatch.setattr(updater, "_open_prs", _REAL_OPEN_PRS)
    monkeypatch.setattr(updater, "_PR_CACHE", {"ts": 0.0, "busy": False, "data": None})
    calls = []
    monkeypatch.setattr(updater, "_list_open_prs", lambda: calls.append(1) or [])
    updater._CHECKS_CACHE["d" * 40] = {"checks": [("ci", "success")], "ts": time.monotonic(), "pending": False}
    updater.manager.versions(force_prs=True)
    assert updater._CHECKS_CACHE == {}, "manual refresh must re-check CI statuses"


def test_versions_snapshot_dedupes_repeated_polls(monkeypatch):
    # Горячий путь versions(refresh_remote=True) за TTL снапшота исполняется один раз:
    # вторая вкладка/тик получает deepcopy кэша без git-subprocess'ов.
    monkeypatch.setattr(updater, "_open_prs", _REAL_OPEN_PRS)
    monkeypatch.setattr(updater, "_PR_CACHE", {"ts": time.monotonic(), "busy": False, "data": []})
    monkeypatch.setattr(updater, "_list_open_prs", lambda: [])
    monkeypatch.setattr(updater, "_REMOTE_REFRESH", {"ts": time.monotonic(), "busy": False})
    monkeypatch.setattr(updater, "_branch_and_upstream", lambda: ("main", "origin/main", "origin", "main"))
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote: None)
    git_calls = []
    def git(args, timeout=30):
        git_calls.append(list(args))
        if args[0] == "fetch":
            return ""
        return "4.1.0sha"
    monkeypatch.setattr(updater, "_git_ok", git)
    monkeypatch.setattr(updater, "_version_or_none", lambda head: "4.1.0")
    monkeypatch.setattr(updater, "_frontend_facts", lambda: dict(FRONTEND))
    monkeypatch.setattr(updater, "_ref_commit_date", lambda ref: None)
    monkeypatch.setattr(updater, "_unpushed_commits", lambda: None)
    monkeypatch.setattr(updater, "_behind_commits", lambda: None)
    monkeypatch.setattr(updater, "_last_pr_for_ref", lambda ref: None)
    monkeypatch.setattr(updater, "_dirty_count", lambda: 0)
    monkeypatch.setattr(updater, "_branches", lambda: [])
    monkeypatch.setattr(updater, "_merged_prs", lambda: [])
    first = updater.manager.versions(refresh_remote=True)["versions"]
    calls_after_first = len(git_calls)
    second = updater.manager.versions(refresh_remote=True)["versions"]
    assert second == first
    assert len(git_calls) == calls_after_first, "snapshot hit must not re-run git subprocesses"


def test_versions_snapshot_stale_after_ttl(monkeypatch):
    monkeypatch.setattr(updater, "_open_prs", _REAL_OPEN_PRS)
    monkeypatch.setattr(updater, "_PR_CACHE", {"ts": time.monotonic(), "busy": False, "data": []})
    monkeypatch.setattr(updater, "_list_open_prs", lambda: [])
    monkeypatch.setattr(updater, "_REMOTE_REFRESH", {"ts": time.monotonic(), "busy": False})
    monkeypatch.setattr(updater, "_branch_and_upstream", lambda: ("main", "origin/main", "origin", "main"))
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote: None)
    compute = []
    real_uncached = updater.UpdateManager._versions_uncached
    def counting_uncached(self, refresh_remote=False, force_prs=False):
        compute.append(1)
        return real_uncached(self, refresh_remote=refresh_remote, force_prs=force_prs)
    monkeypatch.setattr(updater.UpdateManager, "_versions_uncached", counting_uncached)
    monkeypatch.setattr(updater, "_git_ok", lambda args, timeout=30: "4.1.0sha")
    monkeypatch.setattr(updater, "_version_or_none", lambda head: "4.1.0")
    monkeypatch.setattr(updater, "_frontend_facts", lambda: dict(FRONTEND))
    monkeypatch.setattr(updater, "_ref_commit_date", lambda ref: None)
    monkeypatch.setattr(updater, "_unpushed_commits", lambda: None)
    monkeypatch.setattr(updater, "_behind_commits", lambda: None)
    monkeypatch.setattr(updater, "_last_pr_for_ref", lambda ref: None)
    monkeypatch.setattr(updater, "_dirty_count", lambda: 0)
    monkeypatch.setattr(updater, "_branches", lambda: [])
    monkeypatch.setattr(updater, "_merged_prs", lambda: [])
    updater.manager.versions(refresh_remote=True)
    updater._VERSIONS_SNAPSHOT["ts"] -= updater._VERSIONS_SNAPSHOT_TTL + 0.1
    updater.manager.versions(refresh_remote=True)
    assert len(compute) == 2, "stale snapshot must trigger recompute"


def test_etag_matches_rfc7232_variants():
    assert updater._etag_matches('"v5"', '"v5"')
    assert updater._etag_matches('W/"v5"', '"v5"')
    assert updater._etag_matches('"v1", "v5"', '"v5"')
    assert updater._etag_matches('"v5"', '"v6"') is False
    assert updater._etag_matches('', '"v5"') is False


def test_refresh_remote_rest_probe_unchanged_skips_git_network(monkeypatch):
    # ETag-пробник: 304 (unchanged) -> ни ls-remote, ни fetch (0 сети на тике).
    _reset_remote_refresh(monkeypatch)
    monkeypatch.setattr(updater, "_github_head_sha", lambda remote_branch: "unchanged")
    calls = []
    def git(args, timeout=30):
        calls.append(list(args))
        return "4.1.0sha"
    monkeypatch.setattr(updater, "_git_ok", git)
    monkeypatch.setattr(updater, "_version_or_none", lambda head: "4.1.0")
    assert updater.manager.refresh_remote() is False
    assert not any(c[0] == "ls-remote" for c in calls)
    assert not any(c[0] == "fetch" for c in calls)


def test_refresh_remote_rest_probe_sha_changed_fetches_without_ls_remote(monkeypatch):
    _reset_remote_refresh(monkeypatch)
    monkeypatch.setattr(updater, "_github_head_sha", lambda remote_branch: "newsha")
    calls = []
    state = {"fetched": False}
    def git(args, timeout=30):
        calls.append(list(args))
        if args[0] == "fetch":
            state["fetched"] = True
            return ""
        if args[:2] == ["rev-parse", "--verify"]:
            return "newsha" if state["fetched"] else "oldsha"
        raise updater.UpdateError("unexpected %s" % args, "git_failed", 409)
    monkeypatch.setattr(updater, "_git_ok", git)
    assert updater.manager.refresh_remote() is True
    assert any(c[0] == "fetch" for c in calls)
    assert not any(c[0] == "ls-remote" for c in calls)


class _FakeResponse:
    def __init__(self, payload, etag):
        self._payload = json.dumps(payload).encode()
        self.headers = {"ETag": etag} if etag else {}
    def read(self):
        return self._payload
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False


def test_github_head_sha_sends_token_and_etag(monkeypatch):
    monkeypatch.setattr(updater, "_gh_run", lambda args, timeout=20: "tok" if args[:2] == ["auth", "token"] else None)
    seen = {}
    def fake_urlopen(request, timeout=8):
        seen["url"] = request.full_url
        seen["headers"] = {k.lower(): v for k, v in request.header_items()}
        return _FakeResponse({"sha": "a" * 40}, '"etag1"')
    monkeypatch.setattr(updater.urllib.request, "urlopen", fake_urlopen)
    assert updater._github_head_sha("main") == "a" * 40
    assert seen["headers"]["authorization"] == "Bearer tok"
    assert updater._GITHUB_ETAGS["main"] == '"etag1"'


def test_github_head_sha_304_is_free_unchanged(monkeypatch):
    updater._GITHUB_ETAGS["main"] = '"etag1"'
    monkeypatch.setattr(updater, "_gh_run", lambda args, timeout=20: "tok")
    seen = {}
    def fake_urlopen(request, timeout=8):
        seen["headers"] = {k.lower(): v for k, v in request.header_items()}
        raise urllib.error.HTTPError(request.full_url, 304, "Not Modified", {}, None)
    monkeypatch.setattr(updater.urllib.request, "urlopen", fake_urlopen)
    assert updater._github_head_sha("main") == "unchanged"
    assert seen["headers"]["if-none-match"] == '"etag1"'


def test_github_head_sha_failure_falls_back(monkeypatch):
    monkeypatch.setattr(updater, "_gh_run", lambda args, timeout=20: None)
    def fake_urlopen(request, timeout=8):
        raise OSError("offline")
    monkeypatch.setattr(updater.urllib.request, "urlopen", fake_urlopen)
    assert updater._github_head_sha("main") is None


def test_versions_poller_tick_updates_snapshot_and_rev(monkeypatch):
    updater._VERSIONS_SNAPSHOT.update({"data": None, "ts": 0.0, "busy": False, "rev": 0, "consumer_ts": time.monotonic()})
    payloads = [{"n": 1}, {"n": 1}, {"n": 2}]
    seen = []
    def fake_uncached(refresh_remote=False, force_prs=False):
        seen.append(1)
        return payloads[min(len(seen) - 1, len(payloads) - 1)]
    monkeypatch.setattr(updater.manager, "_versions_uncached", fake_uncached)
    updater._versions_poller_tick()
    assert updater._versions_snapshot_rev() == 1
    updater._versions_poller_tick()
    assert updater._versions_snapshot_rev() == 1, "identical payload must not bump rev"
    updater._versions_poller_tick()
    assert updater._versions_snapshot_rev() == 2, "changed payload must bump rev"
    assert updater._VERSIONS_SNAPSHOT["data"] == {"n": 2}


def test_versions_poller_tick_skips_without_consumers(monkeypatch):
    updater._VERSIONS_SNAPSHOT.update({"data": None, "ts": 0.0, "busy": False, "rev": 0, "consumer_ts": 0.0})
    def boom(refresh_remote=False, force_prs=False):
        raise AssertionError("idle poller must not compute")
    monkeypatch.setattr(updater.manager, "_versions_uncached", boom)
    updater._versions_poller_tick()
    assert updater._VERSIONS_SNAPSHOT["data"] is None


def test_versions_poller_tick_skips_when_busy(monkeypatch):
    updater._VERSIONS_SNAPSHOT.update({"data": None, "ts": 0.0, "busy": True, "rev": 0, "consumer_ts": time.monotonic()})
    def boom(refresh_remote=False, force_prs=False):
        raise AssertionError("busy snapshot must not be recomputed by poller")
    monkeypatch.setattr(updater.manager, "_versions_uncached", boom)
    updater._versions_poller_tick()
    assert updater._VERSIONS_SNAPSHOT["busy"] is True, "busy flag must stay owned by the in-flight computation"


def test_ensure_versions_poller_idempotent(monkeypatch):
    created = []
    class FakeThread:
        def __init__(self, target=None, name=None, daemon=None):
            created.append(1)
            self._alive = True
        def is_alive(self):
            return self._alive
        def start(self):
            pass
    monkeypatch.setattr(updater.threading, "Thread", FakeThread)
    updater._POLLER_THREAD = None
    try:
        updater.ensure_versions_poller()
        updater.ensure_versions_poller()
        assert len(created) == 1, "poller thread must start exactly once"
    finally:
        updater._POLLER_THREAD = None


def test_ensure_versions_poller_thread_start_failure_is_safe(monkeypatch):
    class DyingThread:
        def __init__(self, target=None, name=None, daemon=None):
            pass
        def is_alive(self):
            return False
        def start(self):
            raise RuntimeError("can't start new thread")
    monkeypatch.setattr(updater.threading, "Thread", DyingThread)
    updater._POLLER_THREAD = None
    try:
        updater.ensure_versions_poller()
        assert updater._POLLER_THREAD is None, "failed thread must not stay registered"
        updater.ensure_versions_poller()
    finally:
        updater._POLLER_THREAD = None


def test_versions_snapshot_degrades_to_stale_on_compute_failure(monkeypatch):
    updater._VERSIONS_SNAPSHOT.update({"data": {"n": 7}, "ts": time.monotonic() - 999.0, "busy": False, "rev": 3, "consumer_ts": time.monotonic()})
    def boom(refresh_remote=False, force_prs=False):
        raise RuntimeError("resource exhaustion")
    monkeypatch.setattr(updater.manager, "versions", boom)
    rev, payload = updater.manager.versions_snapshot()
    assert payload == {"n": 7}, "read path must serve stale snapshot instead of crashing"
    assert rev == 3


def test_versions_snapshot_503_when_compute_fails_without_data(monkeypatch):
    updater._VERSIONS_SNAPSHOT.update({"data": None, "ts": 0.0, "busy": False, "rev": 0, "consumer_ts": time.monotonic()})
    def boom(refresh_remote=False, force_prs=False):
        raise RuntimeError("boom")
    monkeypatch.setattr(updater.manager, "versions", boom)
    with pytest.raises(updater.UpdateError) as excinfo:
        updater.manager.versions_snapshot()
    assert excinfo.value.status == 503
    assert excinfo.value.code == "snapshot_unavailable"


def test_versions_route_serves_snapshot_and_etag(monkeypatch):
    """Реальный роут GET /api/updates/versions: 200 + ETag из rev (регрессия AttributeError
    на manager.ensure_versions_poller — poller живёт module-level, у UpdateManager метода нет)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api import routes_updates as ru

    monkeypatch.setattr(ru, "ensure_versions_poller", lambda: None)
    monkeypatch.setattr(ru.manager, "versions_snapshot", lambda: (7, {"success": True, "versions": {}}))
    app = FastAPI()
    app.include_router(ru.router)
    client = TestClient(app, base_url="http://localhost:8080", client=("127.0.0.1", 50000))
    resp = client.get("/api/updates/versions")
    assert resp.status_code == 200
    assert resp.headers.get("etag") == '"v7"'
    assert resp.json()["success"] is True
