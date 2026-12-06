# -*- coding: utf-8 -*-
"""
last_pr: номер последнего PR, влитого в ref (для отображения vX#N).
_last_pr_for_ref парсит merge-коммит 'Merge pull request #N' и squash-суффикс '(#N)';
ручные коммиты (rebase/direct push) -> None (UI покажет #manual).
versions() отдаёт last_pr.installed (HEAD) и last_pr.remote (origin/main).
"""
import os
import subprocess

import pytest

from core.updater import manager as updater


def _git(path, *args):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True, text=True, env=env).stdout.strip()


def _commit(path, message):
    _git(path, "add", "-A")
    _git(path, "-c", "user.name=Updater Test", "-c", "user.email=updater@example.invalid", "commit", "-m", message)


@pytest.fixture
def git_repo(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    (repo / "version.py").write_text("VERSION = '1.0.0'\n", encoding="utf-8")
    _commit(repo, "initial")
    monkeypatch.setattr(updater, "BASE", str(repo))
    monkeypatch.setattr(updater, "_LAST_PR_CACHE", {})
    return repo


def test_last_pr_merge_commit(git_repo):
    _git(git_repo, "checkout", "-b", "feature")
    (git_repo / "a.txt").write_text("a\n", encoding="utf-8")
    _commit(git_repo, "feature work")
    _git(git_repo, "checkout", "main")
    _git(git_repo, "-c", "user.name=Updater Test", "-c", "user.email=updater@example.invalid",
         "merge", "--no-ff", "feature", "-m", "Merge pull request #353: feature work")
    assert updater._last_pr_for_ref("HEAD") == 353
    assert updater.last_merged_pr("HEAD") == 353


def test_last_pr_squash_suffix(git_repo):
    (git_repo / "b.txt").write_text("b\n", encoding="utf-8")
    _commit(git_repo, "fix(ui): thing (#354)")
    assert updater._last_pr_for_ref("HEAD") == 354


def test_last_pr_manual_commit_is_none(git_repo):
    (git_repo / "c.txt").write_text("c\n", encoding="utf-8")
    _commit(git_repo, "chore: manual tweak")
    assert updater._last_pr_for_ref("HEAD") is None


def test_last_pr_bad_ref_is_none(git_repo):
    assert updater._last_pr_for_ref("refs/heads/nope") is None


def test_versions_payload_has_last_pr(git_repo, monkeypatch):
    (git_repo / "d.txt").write_text("d\n", encoding="utf-8")
    _commit(git_repo, "chore: manual tweak")
    monkeypatch.setattr(updater, "_open_prs", lambda force=False: [])
    monkeypatch.setattr(updater, "_merged_prs", lambda limit=12: [])
    monkeypatch.setattr(updater.UpdateManager, "refresh_remote", lambda self: False)
    payload = updater.manager.versions(refresh_remote=False)["versions"]
    assert "last_pr" in payload
    assert payload["last_pr"]["installed"] is None  # ручной коммит -> #manual в UI
    assert "remote" in payload["last_pr"]
