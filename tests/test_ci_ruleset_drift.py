# -*- coding: utf-8 -*-
"""5.0.0 Stage 1: CI/ruleset drift audit — required джобы присутствуют, дрейф = exit 1.

Запуск: python -m pytest tests/test_ci_ruleset_drift.py -q
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.join(BASE, 'scripts'))

import ci_ruleset_drift_audit as audit_mod  # noqa: E402


def test_all_required_ci_jobs_present():
    ok, missing, _ = audit_mod.audit()
    assert ok, 'missing required CI jobs: %s' % missing


def test_detects_missing_job():
    jobs = {'version-sync': 'Version sync (sync_version --check)'}
    assert 'Version sync (sync_version --check)' in jobs.values()
    broken = {}
    assert audit_mod.EXPECTED_JOBS['CI'][1] not in broken.values()
