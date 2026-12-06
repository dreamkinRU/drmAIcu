# -*- coding: utf-8 -*-
"""Автоинкремент версии (скилл ui-contracts, правило 4): patch = число коммитов с BASE_SHA,
релизные файлы (version.py/package*.json/доки) из счёта исключены, чтобы сам bump-коммит
не увеличивал версию (chicken-and-egg). Единый источник истины — литерал VERSION в version.py:
его читают бэкенд, _target_version по git-истории и гейты R-175/R-180 — вычисление на лету
для исторических коммитов невозможно, поэтому bump делается атомарным коммитом.

Хук: merge_pr в core/updater/manager.py вызывает compute_auto_version/apply_version после merge
и до push; scripts/sync_version.py --auto — ручной/CI запуск той же логики.
"""
import io
import os
import re
import subprocess
from datetime import date

RELEASE_EXCLUDE = ('version.py', 'package.json', 'package-lock.json', 'README.md', 'docs/')
VERSION_RE = re.compile(r"^VERSION\s*=\s*['\"](\d+\.\d+\.\d+)['\"]", re.M)
BASE_SHA_RE = re.compile(r"^BASE_SHA\s*=\s*['\"]([0-9a-f]{40})['\"]", re.M)
BASE_PATCH_RE = re.compile(r"^BASE_PATCH\s*=\s*(\d+)", re.M)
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


def _default_git_runner(root):
    def run(args, timeout=30):
        proc = subprocess.run(['git', '-C', root] + args, capture_output=True, text=True, timeout=timeout)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or 'git failed')
        return proc.stdout
    return run


def read_base(root):
    """(VERSION, BASE_SHA, BASE_PATCH) из version.py; BASE_* могут отсутствовать (None)."""
    with io.open(os.path.join(root, 'version.py'), encoding='utf-8', newline='') as f:
        text = f.read()
    m = VERSION_RE.search(text)
    if not m:
        raise RuntimeError('version.py: нет VERSION = x.y.z')
    sha = BASE_SHA_RE.search(text)
    patch = BASE_PATCH_RE.search(text)
    return m.group(1), (sha.group(1) if sha else None), (int(patch.group(1)) if patch else None)


def count_since_base(root, base_sha, git_runner=None):
    """Число коммитов BASE_SHA..HEAD, исключая релизные файлы. None при любой ошибке git."""
    if not base_sha:
        return None
    run = git_runner or _default_git_runner(root)
    try:
        args = ['rev-list', '--count', '%s..HEAD' % base_sha, '--', '.']
        for p in RELEASE_EXCLUDE:
            args.append(':(exclude)' + p)
        out = run(args, timeout=30).strip()
        return int(out) if out.isdigit() else None
    except Exception:
        return None


def compute_auto_version(root, git_runner=None):
    """x.y.z = major.minor.(BASE_PATCH + count_since_base) или None, если якорь недоступен."""
    version, base_sha, base_patch = read_base(root)
    if base_sha is None or base_patch is None:
        return None
    count = count_since_base(root, base_sha, git_runner=git_runner)
    if count is None:
        return None
    major, minor, _ = version.split('.')
    return '%s.%s.%d' % (major, minor, base_patch + count)


def _read(root, rel):
    with io.open(os.path.join(root, rel), encoding='utf-8', newline='') as f:
        return f.read()


def _write(root, rel, text):
    with io.open(os.path.join(root, rel), 'w', encoding='utf-8', newline='') as f:
        f.write(text)


def _header_lines(text):
    lines = text.split('\n')
    cut = len(lines)
    for i, ln in enumerate(lines):
        if ln.startswith('## '):
            cut = i
            break
    return lines[:min(cut, HEADER_MAX_LINES)]


def bump_doc_header(text, new_version):
    lines = text.split('\n')
    head = _header_lines(text)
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
    """Append-only строка RELEASE-<ver> после последней RELEASE-строки §13; идемпотентно."""
    tag = 'RELEASE-%s' % version
    sec = roadmap_sec13(text)
    if any(ln.split('|')[1].strip() == tag for ln in sec.split('\n') if ln.startswith('|') and len(ln.split('|')) > 1):
        return text, False
    row = '| %s | %s | Релиз v%s: автоинкремент (patch = коммиты с BASE_SHA); version.py/package.json/package-lock.json → %s; бейджи 5 доков → %s (R-175); scripts/sync_version.py --auto |' % (tag, day, version, version, version)
    lines = sec.split('\n')
    last = max((i for i, ln in enumerate(lines) if ln.startswith('| RELEASE-')), default=None)
    if last is None:
        raise RuntimeError('ROADMAP §13: нет RELEASE-строк, append небезопасен')
    lines.insert(last + 1, row)
    return text.replace(sec, '\n'.join(lines), 1), True


def journal_source(root):
    """Текущий source журнала ('md' по умолчанию; любой сбой → 'md', fail-safe)."""
    try:
        from core import roadmap_journal as rj
        return rj.load_config(root).get('journal_source', 'md')
    except Exception:
        return 'md'


def journal_append_release_safe(root, version, day):
    """P2/P5: append RELEASE-<ver> в data/roadmap/journal.jsonl.

    Пишет при journal_source='jsonl' (cutover) или при shadow=true (dual-write).
    Best-effort: journal никогда не ломает релиз.
    """
    try:
        from core import roadmap_journal as rj
        cfg = rj.load_config(root)
        if cfg.get('journal_source') == 'jsonl' or cfg.get('shadow'):
            rj.append_release(root, version=version, date=day, summary='Релиз v%s' % version)
            return True
    except Exception:
        return False
    return False


def apply_version(root, new_version, day=None):
    """Атомарно обновляет все файлы версии. Возвращает список изменённых файлов."""
    if not re.fullmatch(r'\d+\.\d+\.\d+', new_version):
        raise RuntimeError('версия должна быть x.y.z: %r' % new_version)
    day = day or date.today().strftime('%d.%m.%Y')
    changed = []
    _write(root, 'version.py', VERSION_RE.sub("VERSION = '%s'" % new_version, _read(root, 'version.py'), count=1))
    changed.append('version.py')
    for rel in ('package.json', 'package-lock.json'):
        text = re.sub(r'("version":\s*")\d+\.\d+\.\d+(")', lambda m: m.group(1) + new_version + m.group(2), _read(root, rel), count=2)
        _write(root, rel, text)
        changed.append(rel)
    for rel in DOC_PATHS:
        text, ch = bump_doc_header(_read(root, rel), new_version)
        if ch:
            _write(root, rel, text)
            changed.append(rel)
    if journal_source(root) != 'jsonl':  # P5 cutover: при jsonl §13 md заморожена и не пишется
        text, ch = roadmap_append_release(_read(root, ROADMAP), new_version, day)
        if ch:
            _write(root, ROADMAP, text)
            changed.append(ROADMAP)
    journal_append_release_safe(root, new_version, day)  # P2 dual-write / P5 jsonl-only
    return changed
