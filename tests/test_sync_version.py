# -*- coding: utf-8 -*-
"""Гейт для scripts/sync_version.py (скилл ui-contracts, правило 4): bump только скриптом,
--check валидирует синхронизацию version.py ↔ package*.json ↔ бейджи 5 доков ↔ ROADMAP §13."""
import io
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import sync_version as sv  # noqa: E402


def test_check_mode_green_on_repo():
    proc = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'sync_version.py'), '--check'],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_bump_doc_header_only_in_header():
    text = '# Title\n\n**Версия 4.1.18 Vision** · demo\n\n## Section\n\nВерсия 9.9.9 в теле не трогаем\n'
    out, changed = sv.bump_doc_header(text, '4.1.19')
    assert changed
    assert '**Версия 4.1.19 Vision**' in out
    assert 'Версия 9.9.9 в теле не трогаем' in out  # тело не меняется


def test_bump_doc_header_handoff():
    text = '# H\n\n**Актуально для:** v4.1.18 Vision · 03.12.2026\n'
    out, changed = sv.bump_doc_header(text, '4.1.19')
    assert changed and '**Актуально для:** v4.1.19 Vision' in out


def test_roadmap_append_release_idempotent():
    sec = '## 13. Journal\n\n| RELEASE-4.1.17 | 03.12.2026 | старый релиз |\n\n| LANE-1 | 01.12.2026 | что-то |\n'
    text = sec + '\n## 14. Next\n'
    out, changed = sv.roadmap_append_release(text, '4.1.18', '03.12.2026')
    assert changed and '| RELEASE-4.1.18 | 03.12.2026 |' in out
    assert out.index('RELEASE-4.1.17') < out.index('RELEASE-4.1.18') < out.index('LANE-1')  # после последней RELEASE-строки
    out2, changed2 = sv.roadmap_append_release(out, '4.1.18', '03.12.2026')
    assert not changed2 and out2 == out  # идемпотентно


def test_current_version_format():
    assert sv.current_version().count('.') == 2
