import os
from types import SimpleNamespace

import pytest

from core.updater import manager as updater
from api.routes_updates import _check_local_browser_request


@pytest.fixture
def read_only_env(tmp_path, monkeypatch):
    journal_dir = tmp_path / "journal"
    journal_dir.mkdir()
    monkeypatch.setattr(updater, "BASE", str(tmp_path))
    monkeypatch.setattr(updater, "_JOURNAL_DIR", str(journal_dir))
    monkeypatch.setattr(updater, "_JOURNAL_PATH", str(journal_dir / "journal.json"))
    def git(args, timeout=30):
        joined = tuple(args)
        if joined[:2] == ("rev-parse", "--verify"):
            return "b" * 40
        if joined[:2] == ("rev-parse", "--git-path"):
            return ".git/" + joined[-1]
        if joined == ("rev-parse", "HEAD"):
            return "b" * 40
        if joined == ("symbolic-ref", "--quiet", "--short", "HEAD"):
            return "main"
        if joined == ("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"):
            return "origin/main"
        if joined == ("ls-files", "-u"):
            return ""
        raise AssertionError("unexpected git call: %r" % (args,))
    monkeypatch.setattr(updater, "_git_ok", git)
    monkeypatch.setattr(updater, "_version_or_none", lambda head: "3.19.12")
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote: None)
    monkeypatch.setattr(updater, "_frontend_facts", lambda: {"built": False, "index_path": "dist/index.html", "fingerprint": None, "assets": 0, "updated_at": None})
    return tmp_path


def test_overview_is_single_read_model_without_process_lock(read_only_env, monkeypatch):
    def forbidden_lock():
        raise AssertionError("overview/diagnostics must not take the process lock")
    monkeypatch.setattr(updater, "_process_lock", forbidden_lock)
    patches = {"available": True, "total": 5, "applied": 2, "pending": 3, "locked": False, "journal_pending": False}
    monkeypatch.setattr(updater, "_patch_overview", lambda: dict(patches))
    result = updater.manager.overview()["overview"]
    # running = версия из git HEAD (не фантомный version.py на диске)
    assert result["versions"]["running"] == "3.19.12"
    assert result["versions"]["installed"] == "3.19.12"
    assert "frontend" in result["versions"]
    assert result["patches"] == patches
    assert result["progress"] == {}
    assert result["diagnostics"]["git"]["branch"] == "main"
    assert result["diagnostics"]["git"]["remote_official"] is True
    assert result["diagnostics"]["lock"]["present"] is False


def test_overview_patch_engine_unavailable_is_safe(read_only_env, monkeypatch):
    import patch_engine
    def boom():
        raise RuntimeError("engine down")
    monkeypatch.setattr(patch_engine, "stats", boom)
    result = updater.manager.overview()["overview"]
    assert result["patches"] == {"available": False}


def test_diagnostics_has_no_raw_command_output(read_only_env, monkeypatch):
    updater._save_journal({
        "schema": 1,
        "id": "c" * 32,
        "state": "FAILED",
        "error_code": "environment_failed",
        "environment_steps": [{"step": "npm", "ok": False, "code": 1, "stdout": "SECRET_TOKEN", "stderr": "raw output"}],
    })
    diagnostics = updater.manager.diagnostics()["diagnostics"]
    assert diagnostics["journal"]["state"] == "FAILED"
    assert diagnostics["journal"]["error_code"] == "environment_failed"
    assert diagnostics["journal"]["orphan_tmp"] is False
    assert diagnostics["environment_steps"] == [{"step": "npm", "ok": False, "code": 1, "at": None, "diagnostic": None}]
    assert "SECRET_TOKEN" not in str(diagnostics)
    assert "raw output" not in str(diagnostics)
    assert diagnostics["restart"]["pending"] is False


def test_diagnostics_reports_orphan_tmp_and_blocked_journal(read_only_env):
    with open(updater._JOURNAL_PATH + ".tmp", "w", encoding="utf-8") as stream:
        stream.write("partial")
    diagnostics = updater.manager.diagnostics()["diagnostics"]
    assert diagnostics["journal"]["orphan_tmp"] is True
    os.remove(updater._JOURNAL_PATH + ".tmp")

    with open(updater._JOURNAL_PATH, "w", encoding="utf-8") as stream:
        stream.write("{broken")
    blocked = updater.manager.diagnostics()["diagnostics"]
    assert blocked["journal"]["blocked"] is True
    assert blocked["journal"]["error_code"] == "journal_corrupt"


def test_frontend_facts_read_dist_read_only(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "BASE", str(tmp_path))
    facts = updater._frontend_facts()
    assert facts["built"] is False and facts["fingerprint"] is None

    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html></html>\n", encoding="utf-8")
    (dist / "assets" / "index-abc.js").write_bytes(b"console.log(1)\n")
    first = updater._frontend_facts()
    assert first["built"] is True and first["assets"] == 1
    assert len(first["fingerprint"]) == 64 and first["updated_at"]
    again = updater._frontend_facts()
    assert again["fingerprint"] == first["fingerprint"]
    (dist / "assets" / "index-def.js").write_bytes(b"console.log(2)\n")
    assert updater._frontend_facts()["fingerprint"] != first["fingerprint"]
    assert updater._frontend_facts()["assets"] == 2


def test_restart_health_verifies_actual_frontend(read_only_env, monkeypatch):
    journal = {
        "schema": 1,
        "id": "d" * 32,
        "state": "RESTART_REQUIRED",
        "remote_head": "b" * 40,
        "target_version": updater.RUNNING_VERSION,
        "change_summary": {"frontend_changed": True},
        "frontend_fingerprint": "ee" * 32,
        "environment_steps": [{"step": "frontend_build", "ok": True}],
    }
    monkeypatch.setattr(updater, "_frontend_facts", lambda: {"built": True, "fingerprint": "ee" * 32, "assets": 4})
    health = updater._restart_health(journal)
    assert health["frontend_fingerprint"] == "ee" * 32

    monkeypatch.setattr(updater, "_frontend_facts", lambda: {"built": True, "fingerprint": "ff" * 32, "assets": 4})
    with pytest.raises(updater.UpdateError) as error:
        updater._restart_health(journal)
    assert error.value.code == "restart_frontend_mismatch"


def test_api_overview_and_diagnostics_allow_local_read_without_origin():
    request = SimpleNamespace(
        headers={"host": "localhost:8080"},
        client=SimpleNamespace(host="127.0.0.1"),
    )
    assert _check_local_browser_request(request, require_origin=False) is None


def test_api_overview_route_registered():
    from api import routes_updates
    paths = {route.path for route in routes_updates.router.routes}
    assert "/api/updates/overview" in paths
    assert "/api/updates/diagnostics" in paths


def test_overview_update_available_when_same_version_but_remote_ahead(read_only_env, monkeypatch):
    monkeypatch.setattr(updater, "_patch_overview", lambda: {"available": True})
    monkeypatch.setattr(updater.manager, "versions", lambda refresh_remote=False: {"success": True, "versions": {
        "running": updater.RUNNING_VERSION, "installed": "4.1.13", "cached_remote": "4.1.13",
        "unpushed": None,
        "behind": {"branch": "main", "track": "refs/remotes/origin/main", "count": 2, "commits": []},
        "open_prs": [], "merged_prs": [], "dates": {}}})
    result = updater.manager.overview()["overview"]
    assert result["versions"]["installed"] == result["versions"]["cached_remote"] == "4.1.13"
    assert result["update_available"] is True


def test_overview_update_available_when_version_differs(read_only_env, monkeypatch):
    monkeypatch.setattr(updater, "_patch_overview", lambda: {"available": True})
    monkeypatch.setattr(updater.manager, "versions", lambda refresh_remote=False: {"success": True, "versions": {
        "running": updater.RUNNING_VERSION, "installed": "4.1.13", "cached_remote": "4.1.14",
        "unpushed": None, "behind": {"count": 1, "commits": []},
        "open_prs": [], "merged_prs": [], "dates": {}}})
    assert updater.manager.overview()["overview"]["update_available"] is True


def test_overview_no_update_when_same_version_and_not_behind(read_only_env, monkeypatch):
    monkeypatch.setattr(updater, "_patch_overview", lambda: {"available": True})
    monkeypatch.setattr(updater.manager, "versions", lambda refresh_remote=False: {"success": True, "versions": {
        "running": updater.RUNNING_VERSION, "installed": "4.1.13", "cached_remote": "4.1.13",
        "unpushed": None, "behind": {"count": 0, "commits": []},
        "open_prs": [], "merged_prs": [], "dates": {}}})
    assert updater.manager.overview()["overview"]["update_available"] is False


def test_overview_no_update_when_local_ahead_of_stale_remote(read_only_env, monkeypatch):
    # регрессия «даунгрейда»: installed 4.1.24 > stale cached_remote 4.1.22 — апдейта нет
    monkeypatch.setattr(updater, "_patch_overview", lambda: {"available": True})
    monkeypatch.setattr(updater.manager, "versions", lambda refresh_remote=False: {"success": True, "versions": {
        "running": updater.RUNNING_VERSION, "installed": "4.1.24", "cached_remote": "4.1.22",
        "unpushed": None, "behind": {"count": 0, "commits": []},
        "open_prs": [], "merged_prs": [], "dates": {}}})
    assert updater.manager.overview()["overview"]["update_available"] is False


def test_overview_uses_semver_tuple_compare_not_string_inequality():
    import io
    src = io.open(os.path.join(os.path.dirname(updater.__file__), "..", "..", "core", "updater", "manager.py"), encoding="utf-8").read()
    assert "remote_t > installed_t" in src, "overview должен сравнивать _version_tuple, не строки"
    assert 'versions.get("installed") != versions.get("cached_remote")' not in src.split("def overview")[1].split("def request_restart")[0]


def test_apply_runs_post_merge_py_compile_smoke():
    import io
    src = io.open(os.path.join(os.path.dirname(updater.__file__), "..", "..", "core", "updater", "manager.py"), encoding="utf-8").read()
    apply_block = src.split("def apply(self, operation_id):")[1].split("def prepare(self, operation_id):")[0]
    assert '"smoke:py_compile"' in apply_block and '"-m", "py_compile"' in apply_block
    assert '"post_merge_smoke_failed"' in apply_block
