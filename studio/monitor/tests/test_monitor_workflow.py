# Tests for repo_monitor workflow: pure digest rendering + registration. External HTTP is mocked at activity level.
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import mistralai.workflows as workflows  # noqa: E402
from monitor_workflow import (  # noqa: E402
    FOCUS_ISSUES,
    FOCUS_PRS,
    MonitorInput,
    RepoMonitorWorkflow,
    _render_digest,
)


def _fake_snapshots():
    return [
        {
            "repo": "dreamkinRU/drmAIcu",
            "prs": [{"number": 196, "title": "docs PR", "head": "vibe/docs-actualize-v401-a233a2", "draft": True}],
            "issues": [{"number": 197, "title": "lane48 R-171", "labels": ["enhancement"]}],
            "checks": [
                {"name": "engine", "status": "completed", "conclusion": "success", "url": "https://x/1"},
                {"name": "integration", "status": "completed", "conclusion": "failure", "url": "https://x/2"},
            ],
            "runs": [{"name": "CI", "status": "completed", "conclusion": "failure", "branch": "vibe/x"}],
            "error": None,
        },
        {"repo": "dreamkinRU/other", "prs": [], "issues": [], "checks": [], "runs": [], "error": None},
    ]


def test_digest_render_counts_and_focus():
    digest, prs, issues, failed = _render_digest(_fake_snapshots(), "drmAIcu", FOCUS_PRS, FOCUS_ISSUES, "2026-11-30T12:00:00Z", True)
    assert prs == 1 and issues == 1
    assert "dreamkinRU/drmAIcu" in digest and "⭐" in digest
    assert "PR #196" in digest and "(focus)" in digest
    assert "issue #197" in digest
    assert len(failed) == 1 and "integration" in failed[0]


def test_workflow_registered():
    spec = workflows.get_workflow_definition(RepoMonitorWorkflow)
    assert spec.name == "repo_monitor", spec.name
    assert spec.input_schema["title"] == "MonitorInput"
    assert spec.output_schema["title"] == "MonitorOutput"


def test_input_defaults():
    inp = MonitorInput()
    assert inp.owner == "dreamkinRU" and inp.post_comments is False
    assert inp.repos == [] and inp.focus_repo == "drmAIcu"
    assert RepoMonitorWorkflow is not None
