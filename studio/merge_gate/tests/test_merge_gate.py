# Tests for merge_gate workflow: pure gate helpers + registration. External HTTP is mocked at activity level.
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import mistralai.workflows as workflows  # noqa: E402
from merge_gate_workflow import (  # noqa: E402
    OWNER_ID,
    REQUIRED_CHECKS,
    MergeGateInput,
    MergeGateWorkflow,
    _latest_owner_review,
    _parse_otp_secret,
    _required_checks_ok,
)


def test_otp_ok():
    ok, reason = _parse_otp_secret("pr:221:deadbeef", 221, "deadbeef")
    assert ok and reason == "ok"


def test_otp_mismatch_and_binding():
    ok, _ = _parse_otp_secret("pr:221:deadbeef", 221, "wrong")
    assert not ok
    ok, reason = _parse_otp_secret("pr:222:deadbeef", 221, "deadbeef")
    assert not ok and "another pr" in reason
    ok, reason = _parse_otp_secret("", 221, "deadbeef")
    assert not ok and "empty" in reason
    ok, _ = _parse_otp_secret("pr:221:deadbeef", 221, "")
    assert not ok


def test_owner_review_detection():
    reviews = [
        {"user": {"id": 999}, "state": "APPROVED"},
        {"user": {"id": OWNER_ID}, "state": "CHANGES_REQUESTED"},
        {"user": {"id": OWNER_ID}, "state": "APPROVED"},
    ]
    latest = _latest_owner_review(reviews)
    assert latest is not None and latest["state"] == "APPROVED"
    assert _latest_owner_review([{"user": {"id": 999}, "state": "APPROVED"}]) is None
    stale = [{"user": {"id": OWNER_ID}, "state": "APPROVED"}, {"user": {"id": OWNER_ID}, "state": "CHANGES_REQUESTED"}]
    assert _latest_owner_review(stale)["state"] == "CHANGES_REQUESTED"


def test_required_checks():
    runs = [{"name": c, "status": "completed", "conclusion": "success", "started_at": "2026-11-30T20:00:00Z"} for c in REQUIRED_CHECKS]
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


def test_workflow_registered():
    spec = workflows.get_workflow_definition(MergeGateWorkflow)
    assert spec.name == "merge_gate", spec.name
    assert spec.input_schema["title"] == "MergeGateInput"
    assert spec.output_schema["title"] == "MergeGateOutput"


def test_input_defaults():
    inp = MergeGateInput(pr=221, otp="x")
    assert inp.repo == "dreamkinRU/drmAIcu" and inp.pr == 221 and inp.otp == "x"
    assert MergeGateWorkflow is not None
