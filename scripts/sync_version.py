#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Единственный способ поднять версию drmAIcu (скилл ui-contracts, правило 4).

    python scripts/sync_version.py 4.1.19        # применить bump
    python scripts/sync_version.py --check        # CI-режим: exit 1 при дрейфе, ничего не меняет

Обновляет атомарно: version.py, package.json, package-lock.json (root + packages[""]),
бейджи версии в шапках 5 доков (R-175: README.md, docs/ARCHITECTURE.md, docs/USER_GUIDE.md,
docs/NEW_FEATURES.md — «Версия X …», docs/HANDOFF.md — «Актуально для:** vX …») и
dobavляет append-only строку RELEASE-<ver> в docs/ROADMAP_CONSOLIDATED.md §13 (R-180).
Ничего существующее не удаляет и не перезаписывает построчно — только версии и append.
"""
import io
import os
import re
import sys
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

VERSION_RE = re.compile(r"^VERSION\s*=\s*['\"](\d+\.\d+\.\d+)['\"]", re.M)
BADGE_RE = re.compile(r"(Версия\s+)\d+\.\d+\.\d+")
HANDOFF_RE = re.compile(r"(Актуально для:\*\*\s*v)\d+\.\d+\.\d+")
DOC_PATHS = (
    'README.md',
    'docs/ARCHITECTURE.md',
    'docs/USER_GUIDE.md',
    'docs/NEW_FEATURES.md',
    'docs/HANDOFF.md',
)
HEADER_MAX_LINES = 30
ROADMAP = 'docs/ROADMAP_CONSOLIDATED.md'


def _read(rel):
    with io.open(os.path.join(ROOT, rel), encoding='utf-8', newline='') as f:
        return f.read()


def _write(rel, text):
    with io.open(os.path.join(ROOT, rel), 'w', encoding='utf-8', newline='') as f:
        f.write(text)


def current_version():
    m = VERSION_RE.search(_read('version.py'))
    if not m:
        raise SystemExit('version.py: нет строки VERSION = ...')
    return m.group(1)


def _header_slice(text):
    """Шапка файла до первой строки '## ' (как в R-175 гейте), максимум HEADER_MAX_LINES строк."""
    lines = text.split('\n')
    cut = len(lines)
    for i, ln in enumerate(lines):
        if ln.startswith('## '):
            cut = i
            break
    return lines[:min(cut, HEADER_MAX_LINES)]


def bump_doc_header(text, new_version):
    """Меняет бейдж версии только в шапке файла; возвращает (новый_текст, изменён_ли)."""
    lines = text.split('\n')
    head = _header_slice(text)
    changed = False
    for i, ln in enumerate(head):
        new_ln = BADGE_RE.sub(lambda m: m.group(1) + new_version, ln)
        new_ln = HANDOFF_RE.sub(lambda m: m.group(1) + new_version, new_ln)
        if new_ln != ln:
            lines[i] = new_ln
            changed = True
    return '\n'.join(lines), changed


def roadmap_sec13(text):
    assert '## 13.' in text, 'ROADMAP: нет §13'
    sec = text.split('## 13.', 1)[1]
    nxt = re.search(r'^## ', sec, re.M)
    return sec[:nxt.start()] if nxt else sec


def roadmap_append_release(text, version, day):
    """Append-only: вставляет строку RELEASE-<ver> после последней RELEASE-строки §13. Идемпотентно."""
    tag = 'RELEASE-%s' % version
    sec = roadmap_sec13(text)
    if any(ln.split('|')[1].strip() == tag for ln in sec.split('\n') if ln.startswith('|') and len(ln.split('|')) > 1):
        return text, False
    row = '| %s | %s | Релиз v%s: version.py/package.json/package-lock.json → %s; бейджи 5 доков → %s (R-175); автосинк scripts/sync_version.py |' % (tag, day, version, version, version)
    lines = sec.split('\n')
    last = max((i for i, ln in enumerate(lines) if ln.startswith('| RELEASE-')), default=None)
    if last is None:
        raise SystemExit('ROADMAP §13: нет ни одной RELEASE-строки, append небезопасен — добавьте вручную')
    lines.insert(last + 1, row)
    new_sec = '\n'.join(lines)
    return text.replace(sec, new_sec, 1), True


def apply(new_version):
    if not re.fullmatch(r'\d+\.\d+\.\d+', new_version):
        raise SystemExit('версия должна быть x.y.z, получено: %r' % new_version)
    day = date.today().strftime('%d.%m.%Y')
    _write('version.py', VERSION_RE.sub("VERSION = '%s'" % new_version, _read('version.py'), count=1))
    for rel in ('package.json', 'package-lock.json'):
        text = _read(rel)
        text = re.sub(r'("version":\s*")\d+\.\d+\.\d+(")', lambda m: m.group(1) + new_version + m.group(2), text, count=2)
        _write(rel, text)
    for rel in DOC_PATHS:
        text, changed = bump_doc_header(_read(rel), new_version)
        if changed:
            _write(rel, text)
    text, changed = roadmap_append_release(_read(ROADMAP), new_version, day)
    if changed:
        _write(ROADMAP, text)
    print('ok: версия %s (доки+ROADMAP синхронизированы)' % new_version)


def check():
    """Проверка без изменений: версия в version.py должна совпадать со всеми бейджами и RELEASE-строкой."""
    v = current_version()
    drift = []
    for rel in ('package.json', 'package-lock.json'):
        if ('"version": "%s"' % v) not in _read(rel):
            drift.append(rel)
    for rel in DOC_PATHS:
        head = '\n'.join(_header_slice(_read(rel)))
        if not (BADGE_RE.search(head) and re.search(r'\d+\.\d+\.\d+', BADGE_RE.search(head).group(0)) and v in head
                or HANDOFF_RE.search(head) and v in head):
            drift.append(rel)
    if ('| RELEASE-%s |' % v) not in roadmap_sec13(_read(ROADMAP)):
        drift.append(ROADMAP + ' §13')
    if drift:
        print('DRIFT: %s не синхронизированы с version.py=%s; запустите: python scripts/sync_version.py %s' % (', '.join(drift), v, v))
        return 1
    print('ok: version.py=%s синхронизирован со всеми бейджами и ROADMAP §13' % v)
    return 0


if __name__ == '__main__':
    if len(sys.argv) == 2 and sys.argv[1] == '--check':
        sys.exit(check())
    if len(sys.argv) == 2:
        apply(sys.argv[1])
    else:
        raise SystemExit(__doc__)
