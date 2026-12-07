"""core.roadmap_journal — append-only JSONL-журнал roadmap (P0, план W1/W2).

Машинный source of truth для release/lane/decision-записей вместо парсинга
§13 из docs/ROADMAP_CONSOLIDATED.md. P0 — только модуль: runtime его не читает,
писатели подключаются на P2 (dual-write), тесты — на P3.

Формат: data/roadmap/journal.jsonl, одна JSON-запись на строку:
  {"type": "release|lane|decision|note", "id": "RELEASE-4.1.89", "date": "06.12.2026",
   "refs": ["issue #233", "PR #300"], "summary": "...", ...}

Инварианты (как core/agents/events.py + STORAGE_CONTRACT):
- append-only, fsync после каждой записи;
- symlink/reparse на файле журнала → fail closed (ValueError);
- невалидная запись → fail closed, append не выполняется;
- idempotent append по id (повторный RELEASE-<ver> не дублируется);
- ротация по cap (MAX_RECORDS / MAX_FILE_BYTES), как events._rotate_locked;
- config (data/roadmap/config.json, runtime, gitignored): defaults в коде,
  unknown schema_version → fail closed.
"""
import datetime
import json
import os
import re
import threading

from guards import is_link_or_reparse

JOURNAL_DIR = 'data/roadmap'
JOURNAL_FILE = 'data/roadmap/journal.jsonl'
CONFIG_FILE = 'data/roadmap/config.json'
SCHEMA_VERSION = 1
MAX_RECORDS = 10000
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_SUMMARY = 2000

RECORD_TYPES = {'release', 'lane', 'decision', 'note'}
_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9 ._+/#-]{0,63}$')
_VERSION_RE = re.compile(r'^\d+\.\d+\.\d+$')
_DATE_RE = re.compile(r'^\d{2}\.\d{2}\.\d{4}$')

DEFAULT_CONFIG = {'schema_version': SCHEMA_VERSION, 'journal_source': 'md', 'shadow': True}

_APPEND_LOCK = threading.Lock()


def _root(root):
    return str(root) if root else '.'


def journal_path(root=None):
    return os.path.join(_root(root), JOURNAL_FILE)


def config_path(root=None):
    return os.path.join(_root(root), CONFIG_FILE)


def load_config(root=None):
    """Config журнала: defaults + runtime override из data/roadmap/config.json.

    Fail closed: unknown schema_version → ValueError; symlink/reparse → ValueError.
    """
    cfg = dict(DEFAULT_CONFIG)
    path = config_path(root)
    if not os.path.exists(path):
        return cfg
    if is_link_or_reparse(path):
        raise ValueError('config is symlink/reparse point: %s' % path)
    with open(path, 'r', encoding='utf-8') as f:
        raw = json.load(f)
    if not isinstance(raw, dict):
        raise ValueError('config must be a JSON object')
    version = raw.get('schema_version', SCHEMA_VERSION)
    if int(version) != SCHEMA_VERSION:
        raise ValueError('UNKNOWN_SCHEMA: roadmap journal config schema_version=%r' % version)
    for key in ('journal_source', 'shadow'):
        if key in raw:
            cfg[key] = raw[key]
    if cfg['journal_source'] not in ('md', 'jsonl'):
        raise ValueError('journal_source must be "md" or "jsonl": %r' % cfg['journal_source'])
    return cfg


def validate_date(value):
    if not isinstance(value, str) or not _DATE_RE.match(value):
        return False
    try:
        datetime.datetime.strptime(value, '%d.%m.%Y')
        return True
    except ValueError:
        return False


def validate_record(rec):
    """Валидация записи журнала. Возвращает список ошибок (пустой = валидна)."""
    errors = []
    if not isinstance(rec, dict):
        return ['record must be a JSON object']
    rtype = rec.get('type')
    if rtype not in RECORD_TYPES:
        errors.append('unknown type: %r' % rtype)
    rid = rec.get('id')
    if not isinstance(rid, str) or not _ID_RE.match(rid):
        errors.append('invalid id: %r' % rid)
    if not validate_date(rec.get('date')):
        errors.append('invalid date (DD.MM.YYYY): %r' % rec.get('date'))
    refs = rec.get('refs', [])
    if not isinstance(refs, list) or not all(isinstance(r, str) for r in refs):
        errors.append('refs must be a list of strings')
    summary = rec.get('summary', '')
    if not isinstance(summary, str) or len(summary) > MAX_SUMMARY:
        errors.append('summary must be a string <= %d chars' % MAX_SUMMARY)
    if rtype == 'release':
        version = rec.get('version')
        if not isinstance(version, str) or not _VERSION_RE.match(version):
            errors.append('release requires version X.Y.Z: %r' % version)
        if isinstance(rid, str) and isinstance(version, str) and rid != 'RELEASE-%s' % version:
            errors.append('release id must be RELEASE-<version>: %r vs %r' % (rid, version))
    return errors


def read_records(root=None, limit=None, rtype=None):
    """Чтение journal.jsonl. Fail closed: битая строка/невалидная запись → ValueError."""
    path = journal_path(root)
    if not os.path.exists(path):
        return []
    if is_link_or_reparse(path):
        raise ValueError('journal is symlink/reparse point: %s' % path)
    out = []
    with open(path, 'r', encoding='utf-8') as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError as exc:
                raise ValueError('malformed journal line %d: %s' % (lineno, exc))
            errors = validate_record(rec)
            if errors:
                raise ValueError('invalid journal record at line %d: %s' % (lineno, '; '.join(errors)))
            if rtype is not None and rec.get('type') != rtype:
                continue
            out.append(rec)
    if limit is not None:
        out = out[-int(limit):]
    return out


def has_record(root=None, rec_id=None):
    return any(r.get('id') == rec_id for r in read_records(root))


def _rotate_locked(path):
    with open(path, 'r', encoding='utf-8') as f:
        lines = f.readlines()
    keep = lines[-MAX_RECORDS:]
    tmp = path + '.tmp'
    if is_link_or_reparse(tmp):
        raise ValueError('journal tmp is symlink/reparse point: %s' % tmp)
    with open(tmp, 'w', encoding='utf-8') as f:
        f.writelines(keep)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def append_record(root=None, rec=None):
    """Append-only запись. Fail closed на невалидной записи/symlink. Idempotent по id.

    Возвращает (record, appended: bool).
    """
    errors = validate_record(rec)
    if errors:
        raise ValueError('invalid journal record: %s' % '; '.join(errors))
    with _APPEND_LOCK:
        path = journal_path(root)
        os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
        if os.path.exists(path) and is_link_or_reparse(path):
            raise ValueError('journal is symlink/reparse point: %s' % path)
        if has_record(root, rec.get('id')):
            return rec, False
        if os.path.exists(path) and (os.path.getsize(path) > MAX_FILE_BYTES):
            _rotate_locked(path)
        line = json.dumps(rec, ensure_ascii=False, default=str) + '\n'
        with open(path, 'a', encoding='utf-8') as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
        return rec, True


def append_release(root=None, version=None, date=None, summary='', refs=None):
    rec = {'type': 'release', 'id': 'RELEASE-%s' % version, 'version': version,
           'date': date, 'refs': list(refs or []), 'summary': summary}
    return append_record(root, rec)


def render_markdown(records):
    """Рендер journal.jsonl в markdown-таблицу формата §13 (для golden-миграции и ROADMAP_JOURNAL.md, P4)."""
    lines = ['| Запись | Дата | Решение |', '|---|---|---|']
    for rec in records:
        summary = str(rec.get('summary', '')).replace('|', '\\|').replace('\n', ' ')
        lines.append('| %s | %s | %s |' % (rec.get('id', ''), rec.get('date', ''), summary))
    return '\n'.join(lines) + '\n'


# --- §13 markdown parsing (перенесено из scripts/migrate_sec13_to_journal.py, P7) ---

_REF_RE = re.compile(r'issue #\d+|PR #\d+|R-\d{3}|vibe/[A-Za-z0-9._/-]+', re.I)
_RANGE_DATE_RE = re.compile(r'\d{2}(?:[–-]\d{2})?\.\d{2}\.\d{4}')


def sec13_lines(text):
    assert '## 13.' in text, 'ROADMAP_CONSOLIDATED.md: нет §13'
    sec = text.split('## 13.', 1)[1]
    nxt = re.search(r'^## ', sec, re.M)
    sec = sec[:nxt.start()] if nxt else sec
    return [ln for ln in sec.split('\n') if ln.startswith('|') and not ln.startswith('|---')]


def _norm_date(raw):
    m = _RANGE_DATE_RE.search(raw or '')
    if not m:
        return None
    return re.sub(r'(\d{2})[–-]\d{2}(\.\d{2}\.\d{4})', r'\1\2', m.group(0))


def row_to_record(cells):
    rid, raw_date, summary = cells[0], cells[1], cells[2]
    date = _norm_date(raw_date)
    if not date or not validate_date(date):
        raise ValueError('row without valid date: %r' % rid)
    refs = _REF_RE.findall(summary)
    if rid.startswith('RELEASE-'):
        rec = {'type': 'release', 'id': rid, 'version': rid[len('RELEASE-'):], 'date': date, 'refs': refs, 'summary': summary}
    elif rid.startswith('LANE'):
        rec = {'type': 'lane', 'id': rid, 'date': date, 'refs': refs, 'summary': summary}
    else:
        rec = {'type': 'note', 'id': rid, 'date': date, 'refs': refs, 'summary': summary}
    errors = validate_record(rec)
    if errors:
        raise ValueError('invalid record from row %r: %s' % (rid, '; '.join(errors)))
    return rec


def parse_sec13(text):
    """§13 table → список records. Падает на любой невалидной строке."""
    records = []
    for ln in sec13_lines(text):
        if ln.startswith('| Запись |'):
            continue
        cells = [c.strip() for c in ln.split('|')[1:-1]]
        if len(cells) < 3:
            raise ValueError('bad row (need 3 cells): %r' % ln[:80])
        records.append(row_to_record(cells))
    return records


def records_from_roadmap_md(root=None):
    """Pre-cutover источник: §13 из docs/ROADMAP_CONSOLIDATED.md.
    P4 cutover: если §13 заморожена (нет строк RELEASE-/LANE) — рендер docs/ROADMAP_JOURNAL.md."""
    import io
    root = _root(root)
    path = os.path.join(root, 'docs', 'ROADMAP_CONSOLIDATED.md')
    with io.open(path, encoding='utf-8', newline='') as f:
        text = f.read()
    try:
        rows = [ln for ln in sec13_lines(text) if ln.startswith(('| RELEASE-', '| LANE'))]
    except AssertionError:
        rows = []
    if rows:
        return parse_sec13(text)
    with io.open(os.path.join(root, 'docs', 'ROADMAP_JOURNAL.md'), encoding='utf-8', newline='') as f:
        return parse_sec13('## 13. Journal\n\n' + f.read())


def recent_records(root=None, limit=30):
    """Journal.jsonl если есть, иначе §13 md. Для bootstrap/API summary."""
    path = journal_path(root)
    if os.path.exists(path) and not is_link_or_reparse(path):
        return read_records(root)[-int(limit):]
    return records_from_roadmap_md(root)[-int(limit):]


def recent_records_markdown(root=None, limit=30):
    return render_markdown(recent_records(root, limit))
