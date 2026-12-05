import importlib
import json

import pytest

updater = importlib.import_module("core.updater.manager")


@pytest.fixture(autouse=True)
def _tmp_settings(monkeypatch, tmp_path):
    monkeypatch.setattr(updater, "_SETTINGS_PATH", str(tmp_path / "settings.json"))
    monkeypatch.setattr(updater, "_JOURNAL_DIR", str(tmp_path))
    yield


def test_default_merged_pr_min_interval():
    assert updater._merged_pr_min_interval() == 30.0
    assert updater.get_updater_settings()["merged_pr_cache_sec"] == 30.0


def test_set_and_get_settings_roundtrip():
    saved = updater.set_updater_settings({"merged_pr_cache_sec": 45})
    assert saved["merged_pr_cache_sec"] == 45.0
    assert updater._merged_pr_min_interval() == 45.0
    with open(updater._SETTINGS_PATH, encoding="utf-8") as f:
        assert json.load(f)["merged_pr_cache_sec"] == 45.0


def test_set_settings_rejects_bad_input():
    with pytest.raises(updater.UpdateError):
        updater.set_updater_settings({"merged_pr_cache_sec": 10000})
    with pytest.raises(updater.UpdateError):
        updater.set_updater_settings({"merged_pr_cache_sec": 1})
    with pytest.raises(updater.UpdateError):
        updater.set_updater_settings({"unknown_key": 1})
    with pytest.raises(updater.UpdateError):
        updater.set_updater_settings({"merged_pr_cache_sec": "abc"})
    with pytest.raises(updater.UpdateError):
        updater.set_updater_settings("not-a-dict")
    # невалидные значения не должны затирать сохранённые
    assert updater._merged_pr_min_interval() == 30.0


def test_reader_clamps_out_of_range_file_value():
    with open(updater._SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump({"merged_pr_cache_sec": 10000}, f)
    assert updater._merged_pr_min_interval() == 600.0


def test_corrupt_settings_file_falls_back_to_default():
    with open(updater._SETTINGS_PATH, "w", encoding="utf-8") as f:
        f.write("{not json")
    assert updater._merged_pr_min_interval() == 30.0
