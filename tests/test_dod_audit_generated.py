# -*- coding: utf-8 -*-
"""P8: матрица DOD_AUDIT сгенерирована из журнала — покрытие всех LANE (вариант A)."""
import io
import os
from pathlib import Path

from core import roadmap_journal as rj
from scripts.render_dod_audit import render_matrix

ROOT = Path(__file__).resolve().parent.parent


def _lane_records():
    if os.path.exists(rj.journal_path(ROOT)):
        return [r for r in rj.read_records(ROOT) if r['type'] == 'lane']
    return [r for r in rj.records_from_roadmap_md(ROOT) if r['type'] == 'lane']


def test_generated_matrix_covers_all_journal_lanes():
    lanes = _lane_records()
    assert len(lanes) >= 30
    matrix = render_matrix(lanes)
    for rec in lanes:
        assert ('| %s |' % rec['id']) in matrix, 'lane нет в матрице: %s' % rec['id']


def test_dod_audit_file_matrix_in_sync_with_journal():
    text = io.open(ROOT / 'docs' / 'DOD_AUDIT.md', encoding='utf-8', newline='').read()
    lanes = _lane_records()
    for rec in lanes:
        assert rec['id'] in text, 'DOD_AUDIT.md: нет lane %s (запусти scripts/render_dod_audit.py)' % rec['id']
