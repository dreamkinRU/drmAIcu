# Tests for merge_gate + issue_otp workflows: pure helpers + registration. External HTTP is mocked at activity level.
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import mistralai.workflows as workflows  # noqa: E402
from merge_gate_workflow import (  # noqa: E402
    REQUIRED_CHECKS,
    IssueOtpInput,
    IssueOtpOutput,
    IssueOtpWorkflow,
    MergeGateInput,
    MergeGateWorkflow,
    RegisterOtpInput,
    RegisterOtpOutput,
    RegisterOtpWorkflow,
    _hash_otp,
    _otp_state_ok,
    _parse_exp,
    _required_checks_ok,
)

NOW = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)


def _state(pr=226, otp="a" * 64, exp=None):
    return {"hash": _hash_otp(otp), "pr": pr, "exp": (exp or (NOW + timedelta(minutes=15))).isoformat()}


def test_otp_state_ok():
    ok, reason = _otp_state_ok(_state(), 226, "a" * 64, NOW)
    assert ok and reason == "ok"


def test_otp_state_failures():
    ok, _ = _otp_state_ok(_state(), 226, "b" * 64, NOW)
    assert not ok
    ok, reason = _otp_state_ok(_state(pr=225), 226, "a" * 64, NOW)
    assert not ok and "pr:225" in reason
    ok, reason = _otp_state_ok(_state(exp=NOW - timedelta(minutes=1)), 226, "a" * 64, NOW)
    assert not ok and "expired" in reason
    ok, reason = _otp_state_ok(_state(), 226, "", NOW)
    assert not ok
    ok, reason = _otp_state_ok({"hash": "x"}, 226, "a" * 64, NOW)
    assert not ok
    ok, reason = _otp_state_ok(None, 226, "a" * 64, NOW)
    assert not ok


def test_hash_and_exp_parse():
    assert _hash_otp("abc") == _hash_otp("abc") and len(_hash_otp("abc")) == 64
    assert _parse_exp("2026-12-01T12:00:00+00:00") is not None
    assert _parse_exp("2026-12-01T12:00:00Z") is not None
    assert _parse_exp("garbage") is None


def test_required_checks():
    runs = [{"name": c, "status": "completed", "conclusion": "success", "started_at": "2026-12-01T12:00:00Z"} for c in REQUIRED_CHECKS]
    ok, _ = _required_checks_ok(runs, REQUIRED_CHECKS)
    assert ok
    bad = [dict(r) for r in runs]
    bad[1]["conclusion"] = "failure"
    ok, reason = _required_checks_ok(bad, REQUIRED_CHECKS)
    assert not ok and "failure" in reason
    pending = [dict(r) for r in runs]
    pending[0]["status"] = "in_progress"
    pending[0]["conclusion"] = None
    ok, reason = _required_checks_ok(pending, REQUIRED_CHECKS)
    assert not ok and "not completed" in reason
    skipped = [dict(r) for r in runs]
    skipped[5]["conclusion"] = "skipped"
    ok, _ = _required_checks_ok(skipped, REQUIRED_CHECKS)
    assert ok
    ok, reason = _required_checks_ok(runs[:-1], REQUIRED_CHECKS)
    assert not ok and "missing" in reason


def test_required_checks_sharded():
    runs = [{"name": "Change scope (CI-03 path-filter)", "status": "completed", "conclusion": "success", "started_at": "2026-12-01T12:00:00Z"}]
    for shard in range(1, 11):
        runs.append({"name": f"Patch engine (pytest) — windows-latest — shard {shard}/10 — full", "status": "completed", "conclusion": "success", "started_at": "2026-12-01T12:00:00Z"})
    for c in REQUIRED_CHECKS:
        if "Patch engine" not in c:
            runs.append({"name": c, "status": "completed", "conclusion": "success", "started_at": "2026-12-01T12:00:00Z"})
    ok, reason = _required_checks_ok(runs, REQUIRED_CHECKS)
    assert ok, reason
    bad = [dict(r) for r in runs]
    for r in bad:
        if "shard 7/10" in r["name"] and "windows" in r["name"]:
            r["conclusion"] = "failure"
    ok, reason = _required_checks_ok(bad, REQUIRED_CHECKS)
    assert not ok and "shard 7/10" in reason
    # ubuntu-раннеры отключены: их нет в required checks
    assert not any("ubuntu" in c for c in REQUIRED_CHECKS)
    short = [r for r in runs if not ("shard" in r["name"] and r["name"].endswith("10/10 — full"))]
    ok, reason = _required_checks_ok(short, REQUIRED_CHECKS)
    assert not ok and "incomplete shards" in reason


def test_workflows_registered():
    spec = workflows.get_workflow_definition(MergeGateWorkflow)
    assert spec.name == "merge_gate", spec.name
    assert spec.input_schema["title"] == "MergeGateInput"
    assert spec.output_schema["title"] == "MergeGateOutput"
    spec2 = workflows.get_workflow_definition(IssueOtpWorkflow)
    assert spec2.name == "issue_otp", spec2.name
    assert spec2.input_schema["title"] == "IssueOtpInput"
    assert spec2.output_schema["title"] == "IssueOtpOutput"
    spec3 = workflows.get_workflow_definition(RegisterOtpWorkflow)
    assert spec3.name == "register_otp", spec3.name
    assert spec3.input_schema["title"] == "RegisterOtpInput"
    assert spec3.output_schema["title"] == "RegisterOtpOutput"


def test_issue_otp_output_never_carries_secret():
    out = IssueOtpOutput(note="deprecated", pr=226, exp="", state_repo="r", state_path="p")
    assert "otp" not in out.model_dump(), "IssueOtpOutput must not contain the secret"
    assert "otp" not in IssueOtpOutput.model_fields


def test_register_otp_input_validates_hash_shape():
    inp = RegisterOtpInput(pr=226, otp_hash=_hash_otp("locally-generated-secret"))
    assert len(inp.otp_hash) == 64 and all(c in "0123456789abcdef" for c in inp.otp_hash)
    out = RegisterOtpOutput(ok=True, reason="registered", pr=226, exp="2026-12-01T12:15:00+00:00", state_repo="r", state_path="p")
    assert out.ok and "otp" not in out.model_dump()


def test_input_defaults():
    inp = MergeGateInput(pr=226, otp="x")
    assert inp.repo == "dreamkinRU/drmAIcu" and inp.pr == 226 and inp.otp == "x"
    otp_in = IssueOtpInput(pr=226)
    assert otp_in.ttl_minutes == 15
    assert MergeGateWorkflow is not None and IssueOtpWorkflow is not None and RegisterOtpWorkflow is not None


def test_otp_state_ok_binds_action():
    st = _state()
    st["action"] = "merge:226"
    ok, reason = _otp_state_ok(st, 226, "a" * 64, NOW, action="merge:226")
    assert ok
    ok, reason = _otp_state_ok(st, 226, "a" * 64, NOW, action="push:main")
    assert not ok and "action" in reason
    # без action в state — старое поведение (merge:<pr> по умолчанию)
    ok, _ = _otp_state_ok(_state(), 226, "a" * 64, NOW, action="merge:226")
    assert ok


def test_request_gate_workflow_registered():
    from merge_gate_workflow import RequestGateInput, RequestGateOutput, RequestGateWorkflow
    spec = workflows.get_workflow_definition(RequestGateWorkflow)
    assert spec.name == "request_gate", spec.name
    assert spec.input_schema["title"] == "RequestGateInput"
    assert spec.output_schema["title"] == "RequestGateOutput"
    inp = RequestGateInput(action="merge:262", pr=262, note="agent request")
    assert inp.action == "merge:262" and inp.pr == 262
    out = RequestGateOutput(ok=True, reason="pending registered", action="merge:262", exp="", state_repo="r", state_path="p")
    assert "otp" not in out.model_dump() and "otp" not in RequestGateOutput.model_fields


def test_merge_gate_input_action_default():
    inp = MergeGateInput(pr=262, otp="x")
    assert inp.action == ""
    inp2 = MergeGateInput(pr=262, otp="x", action="merge:262")
    assert inp2.action == "merge:262"


def test_pending_filename_sanitizes_action():
    from merge_gate_workflow import PENDING_DIR, _pending_filename
    assert _pending_filename("merge:262") == f"{PENDING_DIR}/merge:262.json"
    assert _pending_filename("Merge:262") == f"{PENDING_DIR}/merge:262.json"
    weird = _pending_filename("push:vibe/x; rm -rf /")
    assert weird.startswith(f"{PENDING_DIR}/") and weird.endswith(".json")
    assert ";" not in weird and "/" not in weird[len(PENDING_DIR) + 1:-5]
    assert len(_pending_filename("a" * 500)) <= len(PENDING_DIR) + 1 + 100 + 5
    assert _pending_filename("") == f"{PENDING_DIR}/.json"
