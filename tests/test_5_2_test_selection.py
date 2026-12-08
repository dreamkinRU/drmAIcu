# -*- coding: utf-8 -*-
"""5.2 вариант C: select_tests_for_files — changed-file селекция тестов.

Запуск: python -m pytest tests/test_5_2_test_selection.py -q
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.join(BASE, 'scripts'))

import select_tests_for_files as sel  # noqa: E402


def test_module_change_selects_importers_and_smoke():
    out = sel.select(['agent_engine.py'])
    assert 'tests/test_lint_gate.py' in out  # smoke всегда
    assert any('engine' in t or 'agent' in t for t in out)
    assert all(t.startswith('tests/test_') for t in out)


def test_non_python_change_selects_nothing():
    assert sel.select(['src/App.tsx', 'README.md']) == []


def test_wide_change_falls_back_to_full():
    # широкое изменение (ядро + api + плагины) покрывает >60% suite -> full (пустой список)
    wide = ['api/shared.py', 'agent_engine.py', 'main.py', 'guards.py', 'patch_engine.py',
            'core/sandbox/__init__.py', 'core/plugins/manager.py', 'core/router/matrix.py']
    assert sel.select(wide) == []


def test_shared_module_selects_subset_not_full():
    out = sel.select(['api/shared.py'])
    assert out and len(out) < 100  # подмножество, не весь suite


def test_test_file_change_ignored():
    assert sel.select(['tests/test_engine.py']) == []
