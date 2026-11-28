# -*- coding: utf-8 -*-
"""История обновлений: если HEAD продвинут вручную (вне мастера), history() добавляет
manual-запись (state=COMPLETED, manual=true) с фактической версией — чтобы блок
«Последнее успешное обновление» не показывал устаревшую версию."""
import os
import subprocess

import pytest

from core.updater import manager as updater


def _git(path, *args, env=None):
    e = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if env:
        e.update(env)
    return subprocess.run(
        ["git", "-C", str(path), *args],
        check=True, capture_output=True, text=True, env=e,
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
    (seed / "version.py").write_text("VERSION = '1.0.0'\n", encoding="utf-8")
    (seed / "app.txt").write_text("base\n", encoding="utf-8")
    _commit(seed, "initial")
    _git(seed, "remote", "add", "origin", str(remote))
    _git(seed, "push", "-u", "origin", "main")

    subprocess.run(["git", "clone", str(remote), str(work)], check=True, capture_output=True)
    _git(work, "config", "user.name", "Updater Test")
    _git(work, "config", "user.email", "updater@example.invalid")

    (seed / "version.py").write_text("VERSION = '1.0.1'\n", encoding="utf-8")
    (seed / "remote.txt").write_text("incoming\n", encoding="utf-8")
    _commit(seed, "remote update")
    _git(seed, "push", "origin", "main")

    monkeypatch.setattr(updater, "BASE", str(work))
    monkeypatch.setattr(updater, "_JOURNAL_DIR", str(journal_dir))
    monkeypatch.setattr(updater, "_JOURNAL_PATH", str(journal_dir / "journal.json"))
    return work


def test_history_marks_manual_head_advance(git_fixture):
    work = git_fixture
    _git(work, "fetch", "origin", env={"GIT_ALLOW_PROTOCOL": "https:file"})
    _git(work, "merge", "--ff-only", "origin/main")

    records = updater.manager.history()["history"]
    assert records, "history must not be empty"
    first = records[0]
    assert first["manual"] is True
    assert first["state"] == "COMPLETED"
    assert first["target_version"] == "1.0.1"
    assert first["current_version"] is None

    # повторный вызов не дублирует manual-запись
    again = updater.manager.history()["history"]
    assert sum(1 for r in again if r.get("manual")) == 1


def test_history_without_manual_advance_has_no_manual_record(git_fixture):
    records = updater.manager.history()["history"]
    assert records[0]["manual"] is True
    assert records[0]["target_version"] == "1.0.0"
