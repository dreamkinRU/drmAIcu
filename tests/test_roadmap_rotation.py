# -*- coding: utf-8 -*-
"""P9: правило ротации закрытой волны (scripts/rotate_roadmap_wave.py)."""
import pytest

from scripts.rotate_roadmap_wave import rotate, all_done, wave_block

PLAN = '''# plan

### 9.4 План v4.1+

| R-ID | Имя | Статус |
|---|---|---|
| R-171 | A | DONE |
| R-172 | B | DONE |

### 9.5 Статус

text
'''

PLAN_OPEN = PLAN.replace('| R-172 | B | DONE |', '| R-172 | B | OPEN |')
ARCH = '# archive\n'


def test_wave_block_bounds():
    s, e = wave_block(PLAN.split('\n'))
    assert PLAN.split('\n')[s].startswith('### 9.4')
    assert PLAN.split('\n')[e].startswith('### 9.5')


def test_all_done():
    s, e = wave_block(PLAN.split('\n'))
    ok, n = all_done(PLAN.split('\n')[s:e])
    assert ok is True and n == 2
    s, e = wave_block(PLAN_OPEN.split('\n'))
    ok, n = all_done(PLAN_OPEN.split('\n')[s:e])
    assert ok is False


def test_rotate_closed_wave():
    new_plan, new_arch, n = rotate(PLAN, ARCH)
    assert n == 2
    assert 'R-171' not in new_plan
    assert 'docs/ROADMAP_ARCHIVE.md' in new_plan
    assert 'R-171' in new_arch and 'R-172' in new_arch
    assert '### 9.5' in new_plan  # следующая секция на месте


def test_rotate_open_wave_aborts():
    with pytest.raises(RuntimeError):
        rotate(PLAN_OPEN, ARCH)
