# -*- coding: utf-8 -*-
"""Намеренные локальные удаления (UPD-06): политика обновления отличает их от
изменений, которые требуется сохранять. Реестр — data/updater/intentional_deletions.json,
активное удаление помечается git skip-worktree и не попадает в backup/stash."""
import os
import subprocess

import pytest

from core.updater import manager as updater


def _git(path, *args):
    return subprocess.run(
        ["git", "-C", str(path), *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


def _commit(path, message):
    _git(path, "add", "-A")
    _git(path, "-c", "user.name=Updater Test", "-c", "user.email=updater@example.invalid",
         "commit", "-m", message)


@pytest.fixture
def git_fixture(tmp_path, monkeypatch):
    remote = tmp_path / "remote.git"
    seed = tmp_path / "seed"
    work = tmp_path / "work"
    journal_dir = tmp_path / "journal"
    journal_dir.mkdir()

    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
    subprocess.run(["git", "--git-dir", str(remote), "symbolic-ref", "HEAD", "refs/heads/main"], check=True, capture_output=True)
    subprocess.run(["git", "init", "-b", "main", str(seed)], check=True, capture_output=True)
    (seed / "app.txt").write_text("base\n", encoding="utf-8")
    (seed / ".gitignore").write_text("data/updater/\n", encoding="utf-8")
    _commit(seed, "initial")
    _git(seed, "remote", "add", "origin", str(remote))
    _git(seed, "push", "-u", "origin", "main")

    subprocess.run(["git", "clone", str(remote), str(work)], check=True, capture_output=True)
    _git(work, "config", "user.name", "Updater Test")
    _git(work, "config", "user.email", "updater@example.invalid")

    (seed / "remote.txt").write_text("incoming\n", encoding="utf-8")
    _commit(seed, "remote update")
    _git(seed, "push", "origin", "main")

    original_run_git = updater._run_git

    def run_git_for_test(args, timeout=30):
        if args and args[0] == "fetch":
            proc = subprocess.run(
                ["git", "-C", str(work), *args], capture_output=True, text=True,
                timeout=timeout, shell=False, env={**os.environ, "GIT_ALLOW_PROTOCOL": "https:file"},
            )
            return {"ok": proc.returncode == 0, "code": proc.returncode,
                    "stdout": proc.stdout or "", "stderr": proc.stderr or ""}
        return original_run_git(args, timeout)

    monkeypatch.setattr(updater, "_run_git", run_git_for_test)
    monkeypatch.setattr(updater, "BASE", str(work))
    monkeypatch.setattr(updater, "_JOURNAL_DIR", str(journal_dir))
    monkeypatch.setattr(updater, "_JOURNAL_PATH", str(journal_dir / "journal.json"))
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote_name: None)
    return work


def test_deleted_tracked_file_is_local_change_by_default(git_fixture):
    work = git_fixture
    (work / "app.txt").unlink()
    plan = updater.manager.check()["plan"]
    assert plan["local_changes"] is True
    assert plan["local_files"] == ["app.txt"]
    assert plan["deleted_files"] == ["app.txt"]
    assert plan["intentional_deletions"] == []


def test_mark_intentional_deletion_hides_it_from_plan(git_fixture):
    work = git_fixture
    (work / "app.txt").unlink()
    result = updater.manager.mark_intentional_deletion("app.txt")
    assert result["success"] is True
    assert result["active"] == ["app.txt"]
    status = _git(work, "status", "--porcelain")
    assert "app.txt" in status
    assert not _git(work, "ls-files", "-v", "app.txt").startswith("S")

    plan = updater.manager.check()["plan"]
    assert plan["local_changes"] is False
    assert plan["local_files"] == []
    assert plan["intentional_deletions"] == ["app.txt"]


def test_mark_rejects_unsafe_untracked_and_existing_paths(git_fixture):
    work = git_fixture
    with pytest.raises(updater.UpdateError) as error:
        updater.manager.mark_intentional_deletion("../evil.txt")
    assert error.value.code == "unsafe_path"
    with pytest.raises(updater.UpdateError) as error:
        updater.manager.mark_intentional_deletion("nope.txt")
    assert error.value.code == "not_tracked"
    with pytest.raises(updater.UpdateError) as error:
        updater.manager.mark_intentional_deletion("app.txt")
    assert error.value.code == "file_exists"
    assert updater.manager.intentional_deletions()["paths"] == []


def test_apply_with_only_intentional_deletion_stays_clean(git_fixture):
    work = git_fixture
    (work / "app.txt").unlink()
    updater.manager.mark_intentional_deletion("app.txt")
    plan = updater.manager.check()["plan"]
    assert plan["behind"] == 1
    assert plan["local_changes"] is False
    assert not plan["blockers"]

    applied = updater.manager.apply(plan["id"])["journal"]
    assert applied["state"] == "CODE_UPDATED"
    assert applied["intentional_deletions"] == ["app.txt"]
    assert not (work / "app.txt").exists()
    assert (work / "remote.txt").exists()
    assert "app.txt" in _git(work, "status", "--porcelain")
    assert not _git(work, "ls-files", "-v", "app.txt").startswith("S")

    prepared = updater.manager.prepare(plan["id"])["journal"]
    assert prepared["state"] == "COMPLETED"
    assert not (work / "app.txt").exists()
    assert "app.txt" in _git(work, "status", "--porcelain")


def test_apply_preserves_real_changes_but_not_intentional_deletion(git_fixture):
    work = git_fixture
    (work / "app.txt").unlink()
    updater.manager.mark_intentional_deletion("app.txt")
    (work / ".gitignore").write_text("data/updater/\nlocal-only\n", encoding="utf-8")

    plan = updater.manager.check()["plan"]
    assert plan["local_changes"] is True
    assert plan["local_files"] == [".gitignore"]
    assert plan["intentional_deletions"] == ["app.txt"]

    applied = updater.manager.apply(plan["id"])["journal"]
    assert applied["state"] == "CODE_UPDATED"
    assert applied["backup_verified"] is True

    prepared = updater.manager.prepare(plan["id"])["journal"]
    assert prepared["state"] == "COMPLETED"
    assert prepared["local_changes_restored"] is True
    assert (work / ".gitignore").read_text(encoding="utf-8") == "data/updater/\nlocal-only\n"
    assert not (work / "app.txt").exists()
    status = _git(work, "status", "--porcelain")
    assert "app.txt" in status
    assert ".gitignore" in status
    stashed = _git(work, "diff", "--name-only", applied["backup_ref"] + "^", applied["backup_ref"])
    assert "app.txt" not in stashed


def test_unmark_restores_file_and_clears_flag(git_fixture):
    work = git_fixture
    (work / "app.txt").unlink()
    updater.manager.mark_intentional_deletion("app.txt")
    result = updater.manager.unmark_intentional_deletion("app.txt")
    assert result["success"] is True
    assert result["paths"] == []
    assert (work / "app.txt").exists()
    assert _git(work, "ls-files", "-v", "app.txt").startswith("H")

    plan = updater.manager.check()["plan"]
    assert plan["local_changes"] is False
    assert plan["local_files"] == []
    assert plan["intentional_deletions"] == []

    with pytest.raises(updater.UpdateError) as error:
        updater.manager.unmark_intentional_deletion("app.txt")
    assert error.value.code == "not_found"


def test_corrupt_intentional_registry_fails_closed(git_fixture):
    with open(updater._intentional_path(), "w", encoding="utf-8") as stream:
        stream.write("{broken")
    with pytest.raises(updater.UpdateError) as error:
        updater.manager.intentional_deletions()
    assert error.value.code == "intentional_corrupt"


def test_staged_deletion_is_detected_and_markable(git_fixture):
    work = git_fixture
    _git(work, "rm", "app.txt")
    plan = updater.manager.check()["plan"]
    assert plan["deleted_files"] == ["app.txt"]
    assert plan["local_files"] == ["app.txt"]
    assert plan["local_changes"] is True

    result = updater.manager.mark_intentional_deletion("app.txt")
    assert result["active"] == ["app.txt"]

    plan = updater.manager.check()["plan"]
    assert plan["local_changes"] is False
    assert plan["local_files"] == []
    assert plan["intentional_deletions"] == ["app.txt"]
    assert "app.txt" in _git(work, "status", "--porcelain")


def test_state_filters_marked_deletions_from_local_files(git_fixture):
    work = git_fixture
    (work / "app.txt").unlink()
    plan = updater.manager.check()["plan"]
    assert plan["local_files"] == ["app.txt"]

    updater.manager.mark_intentional_deletion("app.txt")

    journal = updater.manager.state()["journal"]
    assert journal["local_files"] == []
    assert journal["local_changes"] is False
    assert journal["intentional_deletions"] == ["app.txt"]


def test_marked_deletion_still_visible_to_git_add(git_fixture):
    work = git_fixture
    (work / "app.txt").unlink()
    updater.manager.mark_intentional_deletion("app.txt")
    _git(work, "add", "-A")
    staged = _git(work, "diff", "--cached", "--name-status", "HEAD")
    assert "D\tapp.txt" in staged


def test_check_prunes_registry_after_deletion_is_committed(git_fixture):
    work = git_fixture
    _git(work, "rm", "app.txt")
    updater.manager.mark_intentional_deletion("app.txt")
    _commit(work, "remove app.txt")
    plan = updater.manager.check()["plan"]
    assert plan["intentional_deletions"] == []
    assert updater.manager.intentional_deletions()["paths"] == []
