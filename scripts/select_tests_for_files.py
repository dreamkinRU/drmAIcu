# -*- coding: utf-8 -*-
"""5.2 (вариант C): changed-file test selection.

По списку изменённых файлов подбирает релевантные tests/test_*.py:
1. прямое соответствие имени: agent_engine.py -> tests со stem 'agent_engine'/'agent'/'engine';
2. импорт-зависимость: test импортирует модуль изменённого файла (import X / from X);
3. всегда добавляется smoke-набор (lint/docs gates), если менялся любой .py.

Выход: строка с файлами через пробел (для `pytest <files>`) или пусто (=> full suite).
Запуск: python scripts/select_tests_for_files.py <file1> [file2 ...]
       echo "$FILES" | xargs python scripts/select_tests_for_files.py
"""
import glob
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SMOKE = ['tests/test_lint_gate.py']

# root-модули ->Bonus-stems для поиска тестов по имени
STEM_BONUS = {
    'agent_engine': ['agent', 'engine'],
    'patch_engine': ['patch'],
    'main': ['app', 'main'],
    'guards': ['guard', 'security'],
}


def _module_of(path):
    base = os.path.basename(path)
    return os.path.splitext(base)[0]


def select(changed_files, root=ROOT):
    tests = sorted(glob.glob(os.path.join(root, 'tests', 'test_*.py')))
    rel_tests = [os.path.relpath(t, root).replace(os.sep, '/') for t in tests]
    test_src = {}
    for t, rel in zip(tests, rel_tests):
        with open(t, encoding='utf-8', errors='replace') as fh:
            test_src[rel] = fh.read()

    changed = [f for f in changed_files if f.endswith('.py') and not f.startswith('tests/')]
    if not changed:
        return []
    modules = {_module_of(f) for f in changed}
    # api/ и core/ пакеты: модуль = имя файла; также матчим по подпапке
    selected = set(SMOKE)
    for rel, src in test_src.items():
        hit = False
        for m in modules:
            if m and (re.search(r'\bimport\s+' + re.escape(m) + r'\b', src)
                      or re.search(r'\bfrom\s+' + re.escape(m) + r'\b', src)
                      or re.search(r'\bfrom\s+(api|core)\.' + re.escape(m) + r'\b', src)):
                hit = True
                break
            for stem in STEM_BONUS.get(m, [m]):
                if stem and stem in os.path.basename(rel):
                    hit = True
                    break
            if hit:
                break
        if hit:
            selected.add(rel)
    # если покрыто >50% всего suite — селекция бессмысленна, возвращаем full
    if len(selected) > 0.5 * len(rel_tests):
        return []
    return sorted(selected)


def main(argv):
    files = [a for a in argv[1:] if a]
    if not files and not sys.stdin.isatty():
        files = [l.strip() for l in sys.stdin if l.strip()]
    print(' '.join(select(files)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
