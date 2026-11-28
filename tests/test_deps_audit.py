# -*- coding: utf-8 -*-
"""DEP-01 (R-031): аудит зависимостей и воспроизводимая установка.

- requirements.txt: каждый пакет импортируется в runtime-коде (не только в tests);
  dev-зависимости (pytest) вынесены в requirements-dev.txt.
- package.json: поле version НЕ трогаем (релизный bump у владельца релиза), но каждая
  запись dependencies/devDependencies (кроме ambient @types/*) должна использоваться
  в src/ / vite.config.js / index.html / tests/*.mjs — мёртвые пакеты удалены (DEP-01),
  lock-файл синхронизирован (npm ci воспроизводим).
- package-lock.json: lockfileVersion, root name/version == package.json, все deps есть
  в lock и нет мёртвых node_modules/<dep>.
- README: инструкции по установке (pip install -r requirements.txt, npm ci).
"""
import io
import json
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# top-level python package -> импорт в runtime-коде
PY_IMPORT = {
    'nicegui': 'nicegui',
    'openai': 'openai',
    'ollama': 'ollama',
    'aiohttp': 'aiohttp',
    'requests': 'requests',
}


def _read(path):
    return io.open(ROOT / path, encoding='utf-8', newline='').read()


def _py_runtime_corpus():
    out = []
    for p in ROOT.rglob('*.py'):
        rel = p.relative_to(ROOT)
        if rel.parts[0] in ('tests', 'node_modules', 'data') or '__pycache__' in rel.parts:
            continue
        try:
            out.append(p.read_text(encoding='utf-8', errors='replace'))
        except OSError:
            continue
    return '\n'.join(out)


def _js_corpus():
    files = list((ROOT / 'src').rglob('*'))
    files += [ROOT / 'vite.config.js', ROOT / 'vite-rollback-plugin.js', ROOT / 'index.html']
    files += list((ROOT / 'tests').glob('*.mjs'))
    out = []
    for p in files:
        if p.is_file():
            try:
                out.append(p.read_text(encoding='utf-8', errors='replace'))
            except OSError:
                pass
    return '\n'.join(out)


def test_requirements_txt_all_used_in_runtime():
    req = _read('requirements.txt')
    entries = [ln.split('#')[0].strip() for ln in req.splitlines()]
    entries = [e for e in entries if e]
    assert entries, 'requirements.txt пуст'
    corpus = _py_runtime_corpus()
    for e in entries:
        name = re.split(r'[=<>!~ ]', e)[0].strip().lower().replace('-', '_')
        token = PY_IMPORT.get(name, name)
        assert re.search(r'\b(import|from)\s+' + re.escape(token) + r'\b', corpus), \
            'requirements.txt: пакет %s (%s) не импортируется в runtime-коде' % (e, token)


def test_requirements_dev_txt_has_pytest_and_not_in_runtime():
    dev = _read('requirements-dev.txt')
    assert 'pytest' in dev
    runtime = _read('requirements.txt')
    assert 'pytest' not in runtime.lower(), 'pytest не должен быть в runtime requirements.txt'


def test_single_python_manifest_no_pyproject():
    # единый манифест Python — requirements*.txt; pyproject.toml/setup.py отсутствуют
    assert not (ROOT / 'pyproject.toml').exists()
    assert not (ROOT / 'setup.py').exists()


def test_package_json_deps_all_used():
    pkg = json.loads(_read('package.json'))
    corpus = _js_corpus()
    # зависимости-инструменты, которые используются через бинарник в npm scripts, а не по имени в коде
    scripts_corpus = ' '.join((pkg.get('scripts') or {}).values())
    tool_alias = {'typescript': 'tsc'}
    for section in ('dependencies', 'devDependencies'):
        for dep in (pkg.get(section) or {}):
            if dep.startswith('@types/'):
                continue  # ambient types, подключаются tsc автоматически
            if dep in corpus:
                continue
            if tool_alias.get(dep) and tool_alias[dep] in scripts_corpus:
                continue
            assert False, \
                'package.json %s: %s не используется в src/config/tests (DEP-01: мёртвая зависимость)' % (section, dep)


def test_package_lock_in_sync():
    pkg = json.loads(_read('package.json'))
    lock = json.loads(_read('package-lock.json'))
    assert lock.get('lockfileVersion', 0) >= 2
    root = lock['packages']['']
    assert root.get('name') == pkg['name']
    # version читаем только для синхронизации lock; сам version в package.json не меняем (релизный bump — владелец релиза)
    assert root.get('version') == pkg['version']
    packages = lock['packages']
    for section in ('dependencies', 'devDependencies'):
        for dep in (pkg.get(section) or {}):
            assert ('node_modules/' + dep) in packages, 'lock не содержит %s' % dep
    # мёртвые пакеты, удалённые в DEP-01, отсутствуют в lock
    for dead in ('node_modules/recharts', 'node_modules/lucide-react', 'node_modules/framer-motion',
                 'node_modules/canvas-confetti', 'node_modules/date-fns', 'node_modules/react-router-dom',
                 'node_modules/@dnd-kit/core', 'node_modules/@supabase/supabase-js',
                 'node_modules/@types/canvas-confetti'):
        assert dead not in packages, 'lock всё ещё содержит мёртвый пакет %s' % dead


def test_readme_install_instructions():
    readme = _read('README.md')
    assert 'pip install -r requirements.txt' in readme
    assert 'npm ci' in readme
    assert 'requirements-dev.txt' in readme


def test_version_field_untouched_single_source():
    # DEP-01 не трогает version: единый источник — version.py, package.json синхронизирован с ним
    ver = _read('version.py')
    m = re.search(r"VERSION\s*=\s*'([^']+)'", ver)
    assert m, 'version.py: VERSION не найден'
    pkg = json.loads(_read('package.json'))
    assert pkg['version'] == m.group(1), 'package.json version должен совпадать с version.py'
