# -*- coding: utf-8 -*-
"""P6: read-only API журнала roadmap — /api/roadmap/*.

Единая машинная точка вместо парсинга md: journal.jsonl (post-cutover) или
§13 ROADMAP_CONSOLIDATED.md (pre-cutover fallback). Только чтение, без side-effects.
"""
import os

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from core import roadmap_journal as rj
from scripts.migrate_sec13_to_journal import parse_sec13

router = APIRouter()
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _records():
    """journal.jsonl если cutover и файл есть, иначе §13 md (pre-cutover).
    P4: если §13 заморожена (нет RELEASE-строк) — читаем рендер docs/ROADMAP_JOURNAL.md."""
    try:
        cfg = rj.load_config(ROOT)
    except Exception:
        cfg = dict(rj.DEFAULT_CONFIG)
    jpath = rj.journal_path(ROOT)
    if cfg.get('journal_source') == 'jsonl' and os.path.exists(jpath):
        return rj.read_records(ROOT), 'journal.jsonl'
    import io
    with io.open(os.path.join(ROOT, 'docs', 'ROADMAP_CONSOLIDATED.md'), encoding='utf-8', newline='') as f:
        roadmap_text = f.read()
    try:
        sec13_rows = [ln for ln in rj.sec13_lines(roadmap_text) if ln.startswith(('| RELEASE-', '| LANE'))]
    except AssertionError:
        sec13_rows = []
    if sec13_rows:
        return parse_sec13(roadmap_text), 'sec13-md'
    with io.open(os.path.join(ROOT, 'docs', 'ROADMAP_JOURNAL.md'), encoding='utf-8', newline='') as f:
        return parse_sec13('## 13. Journal\n\n' + f.read()), 'journal-md'


@router.get('/api/roadmap/journal')
def s_roadmap_journal(limit: int = 200, type: str = ''):
    """Read-only: записи журнала (limit — хвост, type — фильтр release|lane|decision|note)."""
    try:
        records, source = _records()
    except Exception as exc:
        return JSONResponse({'success': False, 'error': 'journal_unavailable', 'detail': str(exc)[:200]}, status_code=503)
    if type:
        records = [r for r in records if r.get('type') == type]
    total = len(records)
    records = records[-max(1, min(int(limit), 1000)):]
    return JSONResponse({'success': True, 'source': source, 'total': total, 'records': records})


@router.get('/api/roadmap/status')
def s_roadmap_status():
    """Read-only: source of truth, счётчики, версия продукта."""
    try:
        cfg = rj.load_config(ROOT)
    except Exception as exc:
        return JSONResponse({'success': False, 'error': 'config_unavailable', 'detail': str(exc)[:200]}, status_code=503)
    try:
        records, source = _records()
    except Exception:
        records, source = [], 'unavailable'
    import re
    import io
    with io.open(os.path.join(ROOT, 'version.py'), encoding='utf-8', newline='') as f:
        m = re.search(r"^VERSION\s*=\s*['\"]([^'\"]+)['\"]", f.read(), re.M)
    return JSONResponse({'success': True, 'journal_source': cfg.get('journal_source'), 'shadow': cfg.get('shadow'),
                         'source': source, 'records': len(records),
                         'lanes': sum(1 for r in records if r.get('type') == 'lane'),
                         'releases': sum(1 for r in records if r.get('type') == 'release'),
                         'version': m.group(1) if m else None})
