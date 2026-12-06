# -*- coding: utf-8 -*-
"""P9: ротация закрытой волны плана (утверждённое правило).

Если все R-ID в живой таблице волны (### 9.4) имеют статус DONE —
таблица целиком уезжает в docs/ROADMAP_ARCHIVE.md, в плане остаётся указатель,
следующая волна начинается новой секцией (append-only, по прецеденту §9.3).

Запуск: python scripts/rotate_roadmap_wave.py [--apply]   (по умолчанию dry-run, abort если волна не закрыта)
"""
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLAN = os.path.join(ROOT, 'docs', 'ROADMAP_CONSOLIDATED.md')
ARCH = os.path.join(ROOT, 'docs', 'ROADMAP_ARCHIVE.md')
WAVE = '### 9.4'


def wave_block(lines, header=WAVE):
    s = next((i for i, ln in enumerate(lines) if ln.startswith(header)), None)
    if s is None:
        raise ValueError('нет секции %s' % header)
    e = len(lines)
    for j in range(s + 1, len(lines)):
        if lines[j].startswith('### ') or lines[j].startswith('## '):
            e = j
            break
    return s, e


def all_done(block_lines):
    rows = [ln for ln in block_lines if ln.startswith('| R-') and not ln.startswith('| R-ID |')]
    if not rows:
        return False
    return all('DONE' in ln for ln in rows), len(rows)


def rotate(plan_text, arch_text, header=WAVE):
    lines = plan_text.split('\n')
    s, e = wave_block(lines, header)
    block = lines[s:e]
    ok, n = all_done(block)
    if not ok:
        raise RuntimeError('волна не закрыта (%d R-строк, не все DONE) — ротация отклонена' % n)
    pointer = [block[0], '', '> Закрытая волна: см. `docs/ROADMAP_ARCHIVE.md` (вынесено, P9).', '']
    new_plan = '\n'.join(lines[:s] + pointer + lines[e:])
    if not arch_text.endswith('\n'):
        arch_text += '\n'
    new_arch = arch_text + '\n## Закрытая волна (вынесено из ROADMAP_CONSOLIDATED.md %s, P9)\n\n' % header + '\n'.join(block).rstrip() + '\n'
    return new_plan, new_arch, n


def main():
    apply = '--apply' in sys.argv
    with io.open(PLAN, encoding='utf-8', newline='') as f:
        plan = f.read()
    with io.open(ARCH, encoding='utf-8', newline='') as f:
        arch = f.read()
    try:
        new_plan, new_arch, n = rotate(plan, arch)
    except RuntimeError as exc:
        print('dry-run: ротация отклонена: %s' % exc)
        return 0 if not apply else 1
    print('dry-run: волна закрыта (%d R-строк), готова к выносу' % n)
    if not apply:
        return 0
    with io.open(PLAN, 'w', encoding='utf-8', newline='') as f:
        f.write(new_plan)
    with io.open(ARCH, 'w', encoding='utf-8', newline='') as f:
        f.write(new_arch)
    print('rotated: %d rows → archive' % n)
    return 0


if __name__ == '__main__':
    sys.exit(main())
