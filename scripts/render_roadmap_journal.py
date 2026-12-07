# -*- coding: utf-8 -*-
"""P4: рендер docs/ROADMAP_JOURNAL.md из источника журнала.

Pre-cutover (journal_source=md): источник — §13 из ROADMAP_CONSOLIDATED.md (через миграцию P1).
Post-cutover (journal_source=jsonl): источник — data/roadmap/journal.jsonl.
Запуск: python scripts/render_roadmap_journal.py
"""
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import roadmap_journal as rj
from scripts.migrate_sec13_to_journal import parse_sec13

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROADMAP = os.path.join(ROOT, 'docs', 'ROADMAP_CONSOLIDATED.md')
OUT = os.path.join(ROOT, 'docs', 'ROADMAP_JOURNAL.md')

HEADER = """# ROADMAP_JOURNAL — журнал релизов и волн (сгенерировано)

> Сгенерировано `scripts/render_roadmap_journal.py`. Не редактировать вручную.
> Источник: `data/roadmap/journal.jsonl` (после cutover) или §13 `docs/ROADMAP_CONSOLIDATED.md` (до cutover, заморожена).

"""


def main():
    cfg = rj.load_config(ROOT)
    jpath = rj.journal_path(ROOT)
    if cfg.get('journal_source') == 'jsonl' and os.path.exists(jpath):
        records = rj.read_records(ROOT)
        source = 'journal.jsonl'
    else:
        with io.open(ROADMAP, encoding='utf-8', newline='') as f:
            roadmap_text = f.read()
        try:
            sec13_rows = [ln for ln in rj.sec13_lines(roadmap_text) if ln.startswith(('| RELEASE-', '| LANE'))]
        except AssertionError:
            sec13_rows = []
        if not sec13_rows:
            # P4 cutover: §13 заморожена — без journal.jsonl рендерить нечего, существующий
            # ROADMAP_JOURNAL.md не затираем пустым выводом.
            print('no journal source (jsonl missing, §13 frozen); keeping existing %s' % OUT)
            return 1
        records = parse_sec13(roadmap_text)
        source = '§13 ROADMAP_CONSOLIDATED.md (pre-cutover)'
    with io.open(OUT, 'w', encoding='utf-8', newline='') as f:
        f.write(HEADER + rj.render_markdown(records))
    print('rendered %d records (%s) → %s' % (len(records), source, OUT))
    return 0


if __name__ == '__main__':
    sys.exit(main())
