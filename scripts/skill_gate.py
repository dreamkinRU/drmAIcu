#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""skill_gate.py — исполняемые гейты из data/skills/*/skill.md (секция gate: во frontmatter).

Сканирует изменённые файлы (git diff --name-only <base>) и исполняет checks каждого скилла,
у которого во frontmatter есть gate:. Fail-closed: любое нарушение → exit 1.

Stdlib-only: парсер frontmatter грузится напрямую из core/skills/models.py (без пакета core.skills).

Запуск:
  python scripts/skill_gate.py [--base origin/main...HEAD] [--skills ui-contracts,repo-status]
                               [--report gate-report.json] [--all] [--json]

Вывод: строки "GATE FAIL <skill> <check> <file>:<line>: <msg>" + опционально JSON-отчёт.
Allowlist legacy-нарушений: data/skills/<name>/gate-allowlist.txt, строки "<check> <file>" ('*' — любой файл).
"""
import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Windows CI (cp1252 console): stdout в UTF-8, иначе print() с кириллицей падает (issue #368).
if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
SKILLS_DIR = os.path.join(ROOT, 'data', 'skills')

CYRILLIC_RE = re.compile(r'[А-Яа-яЁё]')
MD_IMAGE_RE = re.compile(r'!\[[^\]]*\]\(\s*([^)\s]+)[^)]*\)')
ABS_FS_PATH_RE = re.compile(r'^([A-Za-z]:[\\/]|/home/|/Users/|/root/|/tmp/)')
INTERACTIVE_TAG_RE = re.compile(r'<button\b|<input\b|<select\b|<textarea\b|onClick=|onChange=|role="button"')
VERSION_DOC_PATHS = ('README.md', 'docs/ARCHITECTURE.md', 'docs/USER_GUIDE.md',
                     'docs/NEW_FEATURES.md', 'docs/HANDOFF.md')


def _load_models():
    path = os.path.join(ROOT, 'core', 'skills', 'models.py')
    spec = importlib.util.spec_from_file_location('drmaicu_skills_models', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _git(root, args):
    try:
        r = subprocess.run(['git', '-C', root] + args, capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout
    except Exception:
        return 1, ''


def _resolve_base(root, base):
    """Проверяем, что base резолвится; иначе fallback: main...HEAD, затем HEAD~1."""
    if base:
        rc, _ = _git(root, ['rev-parse', '--verify', '--quiet', base.split('...')[0]])
        if rc == 0:
            return base
    for cand in ('origin/main...HEAD', 'main...HEAD', 'HEAD~1'):
        rc, _ = _git(root, ['rev-parse', '--verify', '--quiet', cand.split('...')[0]])
        if rc == 0:
            return cand
    return 'HEAD~1'


def _changed_files(root, base):
    rc, out = _git(root, ['diff', '--name-only', '--diff-filter=ACMR', base])
    if rc != 0:
        return []
    return [ln.strip() for ln in out.splitlines() if ln.strip()]


def _all_files(root):
    rc, out = _git(root, ['ls-files'])
    if rc != 0:
        return []
    return [ln.strip() for ln in out.splitlines() if ln.strip()]


def _glob_to_regex(pat):
    """glob с поддержкой ** (любое число сегментов) и * (внутри сегмента)."""
    i, out = 0, ['^']
    n = len(pat)
    while i < n:
        c = pat[i]
        if c == '*':
            if pat[i:i + 2] == '**':
                out.append('.*')
                i += 2
                if pat[i:i + 1] == '/':
                    i += 1
            else:
                out.append('[^/]*')
                i += 1
        elif c == '?':
            out.append('[^/]')
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    out.append('$')
    return re.compile(''.join(out))


def _read_lines(path):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return f.read().splitlines()
    except OSError:
        return []


def _load_allowlist(skill_dir):
    """-> set of (check, file); '*' — wildcard по файлу."""
    allowed = set()
    p = os.path.join(skill_dir, 'gate-allowlist.txt')
    for ln in _read_lines(p):
        s = ln.strip()
        if not s or s.startswith('#'):
            continue
        parts = s.split(None, 1)
        if len(parts) == 2:
            allowed.add((parts[0], parts[1].strip()))
    return allowed


class Violation:
    def __init__(self, skill, check, file, line, msg):
        self.skill, self.check, self.file, self.line, self.msg = skill, check, file, line, msg

    def key(self):
        return (self.check, self.file)

    def text(self):
        loc = '%s:%d' % (self.file, self.line) if self.file else '-'
        return 'GATE FAIL %s %s %s: %s' % (self.skill, self.check, loc, self.msg)


# ---------------------------------------------------------------- file checks

def check_i18n_only(root, files):
    """В .tsx kirиллица допустима только внутри t('...') или после // (комментарий)."""
    out = []
    for f in files:
        if not f.endswith('.tsx'):
            continue
        for i, ln in enumerate(_read_lines(os.path.join(root, f)), 1):
            for m in CYRILLIC_RE.finditer(ln):
                before = ln[:m.start()]
                if re.search(r"\bt\(\s*$", before) or "t('" in before or 't("' in before:
                    continue
                if '//' in before:
                    continue
                out.append(Violation('', 'i18n-only', f, i, 'хардкод-строка вне t(...): %s' % ln.strip()[:80]))
                break
    return out


def check_testid_on_interactive(root, files):
    """Интерактивный элемент/обработчик в .tsx должен иметь data-testid в той же строке."""
    out = []
    for f in files:
        if not f.endswith('.tsx'):
            continue
        for i, ln in enumerate(_read_lines(os.path.join(root, f)), 1):
            if INTERACTIVE_TAG_RE.search(ln) and 'data-testid' not in ln:
                out.append(Violation('', 'testid-on-interactive', f, i, 'интерактивный элемент без data-testid: %s' % ln.strip()[:80]))
    return out


def check_version_sync(root, files, all_changed):
    """Если изменён version.py, должны меняться и доки с version-шапкой."""
    if 'version.py' not in all_changed:
        return []
    if not any(d in all_changed for d in VERSION_DOC_PATHS):
        return [Violation('', 'version-sync', 'version.py', 1,
                          'version.py изменён без обновления шапок в %s (scripts/sync_version.py)' % ', '.join(VERSION_DOC_PATHS))]
    return []


def check_md_app_served_images(root, files):
    """В .md картинки только relative (/api/...) или публичные http(s); запрещены абсолютные пути ФС, data:, <img>."""
    out = []
    for f in files:
        if not f.endswith('.md'):
            continue
        for i, ln in enumerate(_read_lines(os.path.join(root, f)), 1):
            if '<img' in ln:
                out.append(Violation('', 'md-app-served-images', f, i, 'HTML <img> запрещён, используй markdown ![alt](url)'))
                continue
            for m in MD_IMAGE_RE.finditer(ln):
                url = m.group(1).strip('"\'')
                if url.startswith(('data:', 'mailto:', '#')) or ABS_FS_PATH_RE.match(url):
                    out.append(Violation('', 'md-app-served-images', f, i, 'запрещённый URL картинки: %s' % url[:80]))
    return out


# ---------------------------------------------------------------- repo checks

def check_branch_not_main(root, files, all_changed, base=''):
    rc, branch = _git(root, ['rev-parse', '--abbrev-ref', 'HEAD'])
    branch = branch.strip()
    if branch in ('main', 'master'):
        return [Violation('', 'branch-not-main', '', 0, 'прямой push в %s запрещён — работай через PR/ветку' % branch)]
    return []


def check_clean_worktree(root, files, all_changed, base=''):
    rc, out = _git(root, ['status', '--porcelain'])
    dirty = [ln for ln in out.splitlines() if ln.strip()]
    if dirty:
        return [Violation('', 'clean-worktree', dirty[0][3:].strip(), 0, 'грязный worktree: %d незакоммиченных изменений' % len(dirty))]
    return []


def check_no_divergence(root, files, all_changed, base):
    base_ref = base.split('...')[0]
    rc, out = _git(root, ['rev-list', '--left-right', '--count', '%s...HEAD' % base_ref])
    if rc != 0:
        return []
    parts = out.split()
    left, right = (parts + ['0', '0'])[:2]
    if int(left) > 0 and int(right) > 0:
        return [Violation('', 'no-divergence', '', 0,
                          'divergence с %s: %s коммитов только там, %s только здесь — rebase/merge' % (base_ref, left, right))]
    return []


FILE_CHECKS = {
    'i18n-only': check_i18n_only,
    'testid-on-interactive': check_testid_on_interactive,
    'md-app-served-images': check_md_app_served_images,
}
VERSION_SYNC_CHECK = 'version-sync'
REPO_CHECKS = {
    'branch-not-main': check_branch_not_main,
    'clean-worktree': check_clean_worktree,
    'no-divergence': check_no_divergence,
}


def load_gate_skills(only=None, root=None):
    """-> list of (name, skill_dir, gate_entries). Пропускает каталоги без skill.md."""
    models = _load_models()
    skills_dir = os.path.join(root or ROOT, 'data', 'skills')
    result = []
    if not os.path.isdir(skills_dir):
        return result
    for name in sorted(os.listdir(skills_dir)):
        if only and name not in only:
            continue
        d = os.path.join(skills_dir, name)
        p = os.path.join(d, 'skill.md')
        if not os.path.isfile(p):
            continue
        with open(p, encoding='utf-8') as f:
            meta, _body, _errs = models.parse_frontmatter(f.read())
        gate = meta.get('gate') if isinstance(meta, dict) else None
        if isinstance(gate, list) and gate:
            result.append((name, d, gate))
    return result


def run(root=None, base=None, only=None, scan_all=False):
    root = root or ROOT
    base = _resolve_base(root, base)
    files = _all_files(root) if scan_all else _changed_files(root, base)
    violations = []
    scanned = 0
    for name, skill_dir, gate in load_gate_skills(only, root):
        allowed = _load_allowlist(skill_dir)
        for entry in gate:
            if not isinstance(entry, dict):
                continue
            scope = entry.get('scope') or []
            checks = entry.get('checks') or []
            regexes = [_glob_to_regex(s) for s in scope]
            matched = [f for f in files if any(rx.match(f) for rx in regexes)]
            for chk in checks:
                scanned += 1
                if chk == VERSION_SYNC_CHECK:
                    vs = check_version_sync(root, matched, files)
                elif chk in FILE_CHECKS:
                    vs = FILE_CHECKS[chk](root, matched)
                elif chk in REPO_CHECKS:
                    vs = REPO_CHECKS[chk](root, matched, files, base)
                else:
                    vs = [Violation(name, chk, '', 0, 'unknown check id')]
                for v in vs:
                    v.skill = v.skill or name
                    if (v.check, v.file) in allowed or (v.check, '*') in allowed:
                        continue
                    violations.append(v)
    return base, files, scanned, violations


def main(argv=None):
    ap = argparse.ArgumentParser(description='Исполняемые гейты из data/skills/*/skill.md (gate:)')
    ap.add_argument('--root', default=None, help='корень репо (по умолчанию корень проекта)')
    ap.add_argument('--base', default='origin/main...HEAD', help='diff база, напр. origin/main...HEAD')
    ap.add_argument('--skills', default='', help='фильтр скиллов через запятую')
    ap.add_argument('--report', default='', help='путь JSON-отчёта (напр. gate-report.json)')
    ap.add_argument('--all', action='store_true', help='сканировать все файлы репо (вместо diff)')
    ap.add_argument('--json', action='store_true', help='дублировать вывод в JSON на stdout')
    args = ap.parse_args(argv)

    only = [s.strip() for s in args.skills.split(',') if s.strip()] or None
    root = os.path.abspath(args.root) if args.root else None
    base, files, scanned, violations = run(root=root, base=args.base, only=only, scan_all=args.all)

    lines = []
    for v in violations:
        lines.append(v.text())
    if not violations:
        lines.append('GATE OK base=%s files=%d checks=%d violations=0' % (base, len(files), scanned))
    text = '\n'.join(lines)
    print(text)

    if args.report:
        report = {
            'ok': not violations,
            'base': base,
            'files_scanned': len(files),
            'checks_run': scanned,
            'violations': [
                {'skill': v.skill, 'check': v.check, 'file': v.file, 'line': v.line, 'msg': v.msg}
                for v in violations
            ],
        }
        with open(args.report, 'w', encoding='utf-8') as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
    if args.json:
        print(json.dumps({'ok': not violations, 'violations': [
            {'skill': v.skill, 'check': v.check, 'file': v.file, 'line': v.line, 'msg': v.msg}
            for v in violations]}, ensure_ascii=False))
    return 1 if violations else 0


if __name__ == '__main__':
    sys.exit(main())
