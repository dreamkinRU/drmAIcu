import importlib

import pytest

updater = importlib.import_module("core.updater.manager")
roadmap_journal = importlib.import_module("core.roadmap_journal")

SAMPLE = """line before
<<<<<<< HEAD
ours one
ours two
=======
theirs one
>>>>>>> branch
line after
<<<<<<< HEAD
ours2
=======
theirs2
>>>>>>> branch
"""


def test_parse_conflict_hunks():
    hunks = updater._parse_conflict_hunks(SAMPLE)
    assert [h["id"] for h in hunks] == [0, 1]
    assert hunks[0]["ours"] == ["ours one", "ours two"]
    assert hunks[0]["theirs"] == ["theirs one"]
    assert hunks[1]["ours"] == ["ours2"]
    assert hunks[1]["theirs"] == ["theirs2"]
    assert updater._parse_conflict_hunks("no markers") == []


def test_apply_hunk_resolutions_ours_theirs_both():
    ours = updater._apply_hunk_resolutions(SAMPLE, {0: {"choice": "ours"}, 1: {"choice": "theirs"}})
    assert "ours one" in ours and "theirs2" in ours and "<<<<<<<" not in ours and "theirs one" not in ours
    both = updater._apply_hunk_resolutions(SAMPLE, {0: {"choice": "both", "text": "merged"}, 1: {"choice": "ours"}})
    assert "merged" in both and "ours2" in both and "theirs one" not in both
    with pytest.raises(updater.UpdateError) as exc:
        updater._apply_hunk_resolutions(SAMPLE, {0: {"choice": "ours"}})
    assert exc.value.code == "unresolved_hunks"


def _stub_pr(monkeypatch, prs, conflict_files=None):
    monkeypatch.setattr(updater, "_branch_and_upstream", lambda: ("main", "origin/main", "origin", "main"))
    monkeypatch.setattr(updater, "_validate_official_remote", lambda remote: None)
    monkeypatch.setattr(updater, "_open_prs", lambda force=False: prs)
    if conflict_files is not None:
        monkeypatch.setattr(updater, "_pr_conflict_map", lambda remote, number: ("b" * 40, "a" * 40, conflict_files))


PR = {"number": 400, "title": "feat", "head": "vibe/x", "url": "u", "sha": "b" * 40, "checks": "red", "checks_list": []}


def test_pr_conflicts_returns_files_and_hunks(monkeypatch):
    _stub_pr(monkeypatch, [PR], {"src/a.ts": SAMPLE})
    res = updater.manager.pr_conflicts(400)
    assert res["success"] is True and res["number"] == 400 and res["head_ref"] == "vibe/x"
    assert res["files"] == [{"path": "src/a.ts", "hunks": updater._parse_conflict_hunks(SAMPLE)}]


def test_pr_conflicts_head_mismatch(monkeypatch):
    _stub_pr(monkeypatch, [dict(PR, sha="c" * 40)], {})
    with pytest.raises(updater.UpdateError) as exc:
        updater.manager.pr_conflicts(400)
    assert exc.value.code == "pr_head_mismatch"


def test_pr_conflicts_not_open(monkeypatch):
    _stub_pr(monkeypatch, [], {})
    with pytest.raises(updater.UpdateError) as exc:
        updater.manager.pr_conflicts(400)
    assert exc.value.code == "pr_not_open"


def test_resolve_pr_rejects_unresolved_files(monkeypatch):
    _stub_pr(monkeypatch, [PR], {"src/a.ts": SAMPLE, "src/b.ts": SAMPLE})
    resolutions = [{"path": "src/a.ts", "resolved": True,
                    "hunks": [{"id": 0, "choice": "ours"}, {"id": 1, "choice": "theirs"}]}]
    with pytest.raises(updater.UpdateError) as exc:
        updater.manager.resolve_pr(400, resolutions)
    assert exc.value.code == "unresolved_conflicts"
    assert "src/b.ts" in exc.value.details["files"]


def test_resolve_pr_rejects_bad_choice_and_missing_hunk(monkeypatch):
    _stub_pr(monkeypatch, [PR], {"src/a.ts": SAMPLE})
    with pytest.raises(updater.UpdateError) as exc:
        updater.manager.resolve_pr(400, [{"path": "src/a.ts", "resolved": True, "hunks": [{"id": 0, "choice": "bogus"}]}])
    assert exc.value.code == "invalid_resolutions"
    with pytest.raises(updater.UpdateError) as exc:
        updater.manager.resolve_pr(400, [{"path": "src/a.ts", "resolved": True, "hunks": [{"id": 0, "choice": "ours"}]}])
    assert exc.value.code == "unresolved_conflicts"


def test_resolve_pr_success_pushes_with_lease(monkeypatch):
    _stub_pr(monkeypatch, [PR], {"src/a.ts": SAMPLE})
    monkeypatch.setattr(updater, "_resolve_pr_in_worktree",
                        lambda remote, number, head_ref, expected, files, res_map, msg: ("d" * 40))
    appended = []
    monkeypatch.setattr(roadmap_journal, "append_record", lambda root=None, rec=None: appended.append(rec) or (rec, True))
    resolutions = [{"path": "src/a.ts", "resolved": True,
                    "hunks": [{"id": 0, "choice": "both", "text": "merged"}, {"id": 1, "choice": "ours"}]}]
    res = updater.manager.resolve_pr(400, resolutions, "Resolve conflict (ADR-17)")
    assert res["success"] is True and res["pushed"] is True and res["head"] == "d" * 40
    assert res["head_ref"] == "vibe/x" and res["files"] == ["src/a.ts"]
    assert appended and appended[0]["type"] == "decision" and "ADR17-PR400" in appended[0]["id"]


def test_resolve_pr_no_conflicts(monkeypatch):
    _stub_pr(monkeypatch, [PR], {})
    with pytest.raises(updater.UpdateError) as exc:
        updater.manager.resolve_pr(400, [])
    assert exc.value.code == "no_conflicts"
