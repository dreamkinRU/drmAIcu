# -*- coding: utf-8 -*-
"""Восстановление локальных изменений после fast-forward при конфликте с входящими
изменениями: stash apply --index падает (content / untracked-collision / staged),
manager должен fallback'иться на checkout из backup stash и завершить операцию,
не теряя локальные версии (они остаются в backup ref + bundle)."""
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
    """Remote меняет app.txt и добавляет note.txt/remote.txt — это входящее обновление."""
    remote = tmp_path / "remote.git"
    seed = tmp_path / "seed"
    work = tmp_path / "work"
    journal_dir = tmp_path / "journal"
    journal_dir.mkdir()

    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
    subprocess.run(["git", "--git-dir", str(remote), "symbolic-ref", "HEAD", "refs/heads/main"], check=True, capture_output=True)
    subprocess.run(["git", "init", "-b", "main", str(seed)], check=True, capture_output=True)
    (seed / "app.txt").write_text("base\n", encoding="utf-8")
    (seed / "extra.txt").write_text("extra\n", encoding="utf-8")
    (seed / ".gitignore").write_text("data/updater/\n", encoding="utf-8")
    _commit(seed, "initial")
    _git(seed, "remote", "add", "origin", str(remote))
    _git(seed, "push", "-u", "origin", "main")

    subprocess.run(["git", "clone", str(remote), str(work)], check=True, capture_output=True)
    _git(work, "config", "user.name", "Updater Test")
    _git(work, "config", "user.email", "updater@example.invalid")

    (seed / "app.txt").write_text("remote change\n", encoding="utf-8")
    (seed / "note.txt").write_text("remote note\n", encoding="utf-8")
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


def test_content_conflict_falls_back_and_completes(git_fixture):
    work = git_fixture
    (work / "app.txt").write_text("local change\n", encoding="utf-8")

    plan = updater.manager.check()["plan"]
    assert plan["local_changes"] is True
    applied = updater.manager.apply(plan["id"])["journal"]
    assert applied["state"] == "CODE_UPDATED"

    prepared = updater.manager.prepare(plan["id"])["journal"]
    assert prepared["state"] == "COMPLETED"
    assert prepared["local_changes_restored"] is True
    assert prepared["restore_mode"] == "checkout-fallback"
    assert prepared["restore_conflicts"] == ["app.txt"]
    assert (work / "app.txt").read_text(encoding="utf-8") == "local change\n"
    assert (work / "remote.txt").exists()
    assert _git(work, "ls-files", "-u") == ""
    assert prepared["backup_ref"].startswith("refs/drmaicu/update-backups/")


def test_untracked_collision_with_new_tracked_file(git_fixture):
    work = git_fixture
    (work / "note.txt").write_text("local note\n", encoding="utf-8")

    plan = updater.manager.check()["plan"]
    applied = updater.manager.apply(plan["id"])["journal"]
    assert applied["state"] == "CODE_UPDATED"

    prepared = updater.manager.prepare(plan["id"])["journal"]
    assert prepared["state"] == "COMPLETED"
    assert prepared["restore_mode"] == "checkout-fallback"
    assert "note.txt" in prepared["restore_conflicts"]
    assert (work / "note.txt").read_text(encoding="utf-8") == "local note\n"
    assert _git(work, "ls-files", "-u") == ""


def test_staged_conflict_keeps_index(git_fixture):
    work = git_fixture
    (work / "app.txt").write_text("local staged\n", encoding="utf-8")
    _git(work, "add", "app.txt")

    plan = updater.manager.check()["plan"]
    applied = updater.manager.apply(plan["id"])["journal"]
    prepared = updater.manager.prepare(plan["id"])["journal"]
    assert prepared["state"] == "COMPLETED"
    assert prepared["restore_mode"] == "checkout-fallback"
    assert prepared["restore_conflicts"] == ["app.txt"]
    assert (work / "app.txt").read_text(encoding="utf-8") == "local staged\n"
    assert "app.txt" in _git(work, "diff", "--cached", "--name-only")


def test_no_conflict_uses_stash_index_mode(git_fixture):
    work = git_fixture
    (work / "extra.txt").write_text("local extra\n", encoding="utf-8")

    plan = updater.manager.check()["plan"]
    applied = updater.manager.apply(plan["id"])["journal"]
    prepared = updater.manager.prepare(plan["id"])["journal"]
    assert prepared["state"] == "COMPLETED"
    assert prepared["restore_mode"] == "stash-index"
    assert not prepared.get("restore_conflicts")
    assert (work / "extra.txt").read_text(encoding="utf-8") == "local extra\n"
    assert (work / "app.txt").read_text(encoding="utf-8") == "remote change\n"


def test_intentional_deletion_conflicting_with_update(git_fixture):
    work = git_fixture
    (work / "app.txt").unlink()
    updater.manager.mark_intentional_deletion("app.txt")
    plan = updater.manager.check()["plan"]
    assert plan["local_changes"] is False
    assert plan["intentional_deletions"] == ["app.txt"]

    applied = updater.manager.apply(plan["id"])["journal"]
    assert applied["state"] == "CODE_UPDATED"
    assert not (work / "app.txt").exists()
    assert not _git(work, "ls-files", "-v", "app.txt").startswith("S")
    assert "app.txt" in _git(work, "status", "--porcelain")

    prepared = updater.manager.prepare(plan["id"])["journal"]
    assert prepared["state"] == "COMPLETED"
    assert not (work / "app.txt").exists()
