import importlib

updater = importlib.import_module("core.updater.manager")

FRONTEND = {"built": True, "index_path": "dist/index.html", "fingerprint": "ab" * 32, "assets": 3, "updated_at": "2026-11-28T10:00:00+00:00"}


def test_versions_independent_of_journal(monkeypatch):
    def git(args):
        return {"HEAD": "local", "refs/remotes/origin/main": "remote"}[args[-1]]
    monkeypatch.setattr(updater, "_git_ok", git)
    monkeypatch.setattr(updater, "_version_or_none", lambda head: {"local": "3.19.8", "remote": "3.19.9"}[head])
    monkeypatch.setattr(updater, "_frontend_facts", lambda: dict(FRONTEND))
    def forbidden():
        raise AssertionError("must not read journal")
    monkeypatch.setattr(updater, "_load_journal", forbidden)
    assert updater.manager.versions()["versions"] == {
        "running": updater.RUNNING_VERSION, "installed": "3.19.8", "cached_remote": "3.19.9", "frontend": FRONTEND,
        "dates": {"running": None, "installed": None, "cached_remote": None}}


def test_versions_dates_from_commit_times(monkeypatch):
    def git(args):
        if args[0] == "log":
            return {"HEAD": "2026-11-30T12:00:00+00:00", "refs/remotes/origin/main": "2026-12-01T09:30:00+00:00"}[args[-1]]
        return {"HEAD": "local", "refs/remotes/origin/main": "remote"}[args[-1]]
    monkeypatch.setattr(updater, "_git_ok", git)
    monkeypatch.setattr(updater, "_version_or_none", lambda head: {"local": "4.0.1", "remote": "4.0.2"}[head])
    monkeypatch.setattr(updater, "_frontend_facts", lambda: dict(FRONTEND))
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
    result = updater.manager.versions()["versions"]
    assert result["installed"] == "3.19.8"
    assert result["cached_remote"] is None
    assert result["frontend"]["built"] is False
    assert result["dates"] == {"running": None, "installed": None, "cached_remote": None}
