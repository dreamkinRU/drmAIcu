# -*- coding: utf-8 -*-
"""LINT-01: pyflakes-gate (аудит-харднинг, lane39) — runtime-источники без dead imports/locals.

Тест запускается только когда установлен pyflakes (requirements-dev.txt; CI ставит pyflakes
в job engine и integration). Намеренные исключения — паттерны проекта:
- `__init__.py` — re-export поверхность пакетов (пропускаем целиком);
- строки с `# noqa` — lazy-probe импорты (mss/paddleocr/piper/openwakeword/...) и re-export в api/shared.py;
- relative `from . import X` ("'....' imported but unused") — привязка субмодуля к пакету
  (core.skills.contract_v2, core.mcp.auth), используется как `from core.skills import contract_v2`.
"""
import io
import os
import re

import pytest

pytest.importorskip('pyflakes')
from pyflakes import api as _pf_api
from pyflakes import reporter as _pf_reporter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP_DIRS = {'tests', 'data', 'node_modules', 'dist', '__pycache__', 'patch', 'backups', 'project_archive', 'docs'}
RELATIVE_SUBMODULE = re.compile(r"'\.[^']+' imported but unused")


class _Collector(_pf_reporter.Reporter):
    def __init__(self):
        self.messages = []

    def flake(self, msg):
        self.messages.append(msg)

    def unexpectedError(self, filename, msg):
        self.messages.append(msg)

    def syntaxError(self, filename, msg, lineno, offset, text):
        raise AssertionError('LINT-01 syntax error %s:%s: %s' % (filename, lineno, msg))


def _runtime_py_files():
    out = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith('.')]
        for fn in filenames:
            if fn.endswith('.py') and fn != '__init__.py':
                out.append(os.path.join(dirpath, fn))
    return sorted(out)


def _has_noqa(path, lineno):
    if not lineno:
        return False
    try:
        with io.open(path, encoding='utf-8', errors='replace') as f:
            lines = f.readlines()
    except OSError:
        return False
    return 0 < lineno <= len(lines) and '# noqa' in lines[lineno - 1]


def test_runtime_sources_pass_pyflakes_gate():
    files = _runtime_py_files()
    assert files, 'LINT-01: no runtime .py files found'
    problems = []
    for path in files:
        rep = _Collector()
        _pf_api.checkPath(path, rep)
        for msg in rep.messages:
            text = str(msg)
            if RELATIVE_SUBMODULE.search(text):
                continue
            if _has_noqa(path, getattr(msg, 'lineno', 0)):
                continue
            problems.append('%s:%s: %s' % (os.path.relpath(path, ROOT), getattr(msg, 'lineno', '?'), text))
    assert not problems, 'LINT-01 pyflakes findings:\n' + '\n'.join(problems)
