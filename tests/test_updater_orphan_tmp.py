# -*- coding: utf-8 -*-
"""R-162 (UPD-07, lane11, issue #126): auto-clean orphan `journal.json.tmp` at terminal state.

Если `journal.json.tmp` существует и state терминальный (`IDLE`/`COMPLETED`/`FAILED`,
а при отсутствии `journal.json` — state из самого tmp, иначе `IDLE`), `_load_journal`
сам удаляет orphan tmp (событие `orphan_tmp_removed` в journal + counter
`updater.orphan_tmp_removed` в core.obs) вместо блокировки 423. При mid-operation
state блокировка `journal_temp_orphan` (423) сохраняется (recovery flow).
"""
import json
import os

import pytest

from core import obs as _obs
from core.updater import manager as updater


@pytest.fixture
def journal_env(tmp_path, monkeypatch):
    journal_dir = tmp_path / "journal"
    journal_dir.mkdir()
    monkeypatch.setattr(updater, "BASE", str(tmp_path))
    monkeypatch.setattr(updater, "_JOURNAL_DIR", str(journal_dir))
    monkeypatch.setattr(updater, "_JOURNAL_PATH", str(journal_dir / "journal.json"))
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote: None)
    monkeypatch.setattr(updater, "_frontend_facts", lambda: {"built": False, "index_path": "dist/index.html", "fingerprint": None, "assets": 0, "updated_at": None})
    monkeypatch.setattr(updater, "_version_or_none", lambda head: "3.19.19")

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
    _obs.reset()
    return journal_dir


def _write_journal(state, **extra):
    data = {"schema": 1, "state": state, "updated_at": updater._now()}
    data.update(extra)
    with open(updater._JOURNAL_PATH, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False)
    return data


def _write_tmp(content='{"schema":1}'):
    with open(updater._JOURNAL_PATH + ".tmp", "w", encoding="utf-8") as stream:
        stream.write(content)


def _saved_journal():
    with open(updater._JOURNAL_PATH, "r", encoding="utf-8") as stream:
        return json.load(stream)


def test_orphan_tmp_removed_at_completed(journal_env):
    # (а) tmp + COMPLETED -> tmp удалён, операция идёт, событие + метрика записаны
    _write_journal("COMPLETED", id="a" * 32)
    _write_tmp()
    journal = updater._load_journal()
    assert journal["state"] == "COMPLETED"
    assert not os.path.exists(updater._JOURNAL_PATH + ".tmp")
    saved = _saved_journal()
    assert any(event.get("event") == "orphan_tmp_removed" for event in saved.get("events", []))
    assert _obs.snapshot_metrics()["counters"].get("updater.orphan_tmp_removed") == 1
    assert any(row["kind"] == "updater.orphan_tmp_removed" for row in _obs.query(limit=100))


def test_orphan_tmp_keeps_423_at_applying(journal_env):
    # (б) tmp + APPLYING -> блокировка 423 сохраняется, tmp на месте, метрики нет
    _write_journal("APPLYING", id="b" * 32)
    _write_tmp()
    with pytest.raises(updater.UpdateError) as error:
        updater._load_journal()
    assert error.value.code == "journal_temp_orphan"
    assert error.value.status == 423
    assert os.path.exists(updater._JOURNAL_PATH + ".tmp")
    assert _obs.snapshot_metrics()["counters"].get("updater.orphan_tmp_removed") is None


def test_orphan_tmp_removed_at_idle(journal_env):
    # (в) tmp + IDLE -> автоснос
    _write_journal("IDLE")
    _write_tmp()
    assert updater._load_journal()["state"] == "IDLE"
    assert not os.path.exists(updater._JOURNAL_PATH + ".tmp")
    assert any(event.get("event") == "orphan_tmp_removed" for event in _saved_journal().get("events", []))


def test_orphan_tmp_only_without_journal_creates_idle(journal_env):
    # (г) journal.json отсутствует, только tmp -> автоснос, journal создаётся IDLE
    _write_tmp("partial")
    journal = updater._load_journal()
    assert journal["state"] == "IDLE"
    assert not os.path.exists(updater._JOURNAL_PATH + ".tmp")
    saved = _saved_journal()
    assert saved["state"] == "IDLE"
    assert any(event.get("event") == "orphan_tmp_removed" for event in saved.get("events", []))
    assert _obs.snapshot_metrics()["counters"].get("updater.orphan_tmp_removed") == 1


def test_orphan_tmp_with_mid_operation_state_in_tmp_keeps_423(journal_env):
    # нет journal.json, но сам tmp — in-flight запись mid-operation -> блокировка сохраняется
    _write_tmp('{"schema":1,"state":"APPLYING"}')
    with pytest.raises(updater.UpdateError) as error:
        updater._load_journal()
    assert error.value.code == "journal_temp_orphan"
    assert error.value.status == 423
    assert os.path.exists(updater._JOURNAL_PATH + ".tmp")


def test_state_proceeds_after_auto_clean(journal_env):
    # (а) end-to-end: manager.state() проходит после автоснса tmp при COMPLETED
    _write_journal("COMPLETED", id="c" * 32)
    _write_tmp()
    result = updater.manager.state()["journal"]
    assert result["state"] == "COMPLETED"
    assert not os.path.exists(updater._JOURNAL_PATH + ".tmp")


def test_diagnostics_stays_read_only_and_keeps_orphan_tmp(journal_env):
    # diagnostics/overview read-only: orphan tmp не удаляют, блокировка видна
    _write_journal("IDLE")
    _write_tmp()
    diagnostics = updater.manager.diagnostics()["diagnostics"]
    assert diagnostics["journal"]["orphan_tmp"] is True
    assert diagnostics["journal"]["blocked"] is True
    assert diagnostics["journal"]["error_code"] == "journal_temp_orphan"
    assert os.path.exists(updater._JOURNAL_PATH + ".tmp")
