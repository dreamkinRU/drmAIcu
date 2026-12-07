# -*- coding: utf-8 -*-
"""CI-03 (R-029) + CI-02 (R-028) + OPS-01 (R-030), lane2 CI/OPS, issue #94: guard-тесты политики CI в .github/workflows/ci.yml.

Проверяем текстом (без yaml-зависимости, stdlib-only):
- job `Integration (pytest)` (CI-02) на windows-latest (ubuntu отключён), e2e-тесты, slim-deps без nicegui;
- адаптивный gate (CI-03): job `change-scope` с path-filter (docs/md-only PR -> docs-gate),
  полный suite — в nightly (schedule cron) и по label `full-ci`; engine job с двумя условными шагами;
- job `ops-smoke-parse` (OPS-01): скрипт `scripts/smoke_windows.ps1` только парсится (Parser::ParseFile + ASCII/no-BOM), без запуска.
"""
import io
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CI_YML = os.path.join(ROOT, '.github', 'workflows', 'ci.yml')


def _ci_text():
    # CRLF checkout на Windows не должен ломать regex (нормализуем в LF)
    return io.open(CI_YML, encoding='utf-8', newline='').read().replace('\r\n', '\n')


def _job_block(text, name):
    m = re.search(r'(?m)^  %s:\n(.*?)(?=^  [a-zA-Z0-9_-]+:|\Z)' % re.escape(name), text, re.S)
    assert m, 'job %r not found in ci.yml' % name
    return m.group(1)


def test_integration_job_runs_e2e_on_windows_with_slim_deps():
    text = _ci_text()
    assert 'Integration (pytest)' in text
    block = _job_block(text, 'integration')
    assert 'windows-latest' in block and 'ubuntu-latest' not in block, 'integration job только windows (ubuntu отключён)'
    assert 'tests/test_e2e_api.py' in block
    assert 'pip install -c ci-constraints.txt fastapi httpx pytest' in block, 'integration job должен ставить зависимости с pin-constraints'
    assert 'requirements.txt' not in block, 'integration job должен ставить минимум без nicegui, не requirements.txt'


def test_engine_job_has_adaptive_docs_only_gate_and_full_suite():
    text = _ci_text()
    engine = _job_block(text, 'engine')
    assert re.search(r'needs:\s*(\[[^\]]*)?change-scope', engine), 'engine должен need-ить change-scope'
    assert "needs.change-scope.outputs.mode == 'docs-only'" in engine, 'docs-only step (path-filter) missing'
    assert "needs.change-scope.outputs.mode == 'frontend'" in engine, 'frontend-only step (path-filter) missing'
    assert 'tests/test_shell_layout_ui.py' in engine
    assert 'tests/test_docs_hygiene.py' in engine
    assert "needs.change-scope.outputs.mode == 'full'" in engine, 'full-suite step missing'
    # шарды по предвычисленным спискам файлов: шард не платит за full collection всего tests/
    assert 'python -m pytest ${{ matrix.files }} -v' in engine, 'full step must run precomputed shard file list'
    assert '--splits' not in engine and '--group' not in engine, 'pytest-split уходит: каждый шард видел весь tests/'
    assert ('cache: pip' in engine) or ('actions/cache/restore' in engine and 'pydeps' in engine), \
        'deps должны кэшироваться между шардами: cache: pip в engine ИЛИ shared .ci-pydeps (engine-env + cache/restore)'
    assert 'fromJSON(needs.change-scope.outputs.engine_matrix)' in engine, 'adaptive matrix missing'
    integration = _job_block(text, 'integration')
    assert "needs.change-scope.outputs.mode == 'full'" in integration, 'integration must run only in full mode'
    e2e = _job_block(text, 'e2e-regression')
    assert "needs.change-scope.outputs.mode == 'full'" in e2e, 'e2e-regression must run only in full mode' 


def test_change_scope_path_filter_docs_md_only_plus_full_ci_label():
    text = _ci_text()
    scope = _job_block(text, 'change-scope')
    assert 'docs_only' in scope
    assert r'^docs/.*\.md$' in scope, 'path-filter должен матчить только docs/**/*.md'
    assert r'^(src/|' in scope, 'frontend path-filter (src/) missing'
    assert 'mode=frontend' in scope
    assert 'engine_matrix' in scope
    assert 'python scripts/ci_shard_matrix.py' in scope, 'full mode должен вычислять matrix из scripts/ci_shard_matrix.py'
    assert 'full-ci' in scope, 'label full-ci должен форсировать полный suite'


def test_shard_matrix_script_balances_and_covers_all_test_files():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        'ci_shard_matrix', os.path.join(ROOT, 'scripts', 'ci_shard_matrix.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    groups, loads = mod.shard_files()
    assert len(groups) == 4
    flat = sorted(f for g in groups for f in g)
    expected = sorted('tests/' + os.path.basename(p)
                      for p in __import__('glob').glob(os.path.join(ROOT, 'tests', 'test_*.py')))
    assert flat == expected, 'шардинг обязан покрывать все tests/test_*.py ровно один раз'
    assert all(g for g in groups), 'пустых шардов быть не должно'
    assert max(loads) - min(loads) <= max(loads) // len(groups) + 1, 'баланс по числу тестов разъехался'


def test_main_push_runs_only_main_health_smoke():
    # Phase 2.3 (main-green): прямой push в main не должен гонять полные шарды
    # (они падали бы на branch-not-main by design) — только main-health smoke.
    text = _ci_text()
    health = _job_block(text, 'main-health')
    assert "if: github.event_name == 'push' && github.ref == 'refs/heads/main'" in health
    assert 'tests/test_docs_hygiene.py' in health and 'tests/test_ci_gate.py' in health
    assert '--skills ui-contracts' in health, 'на main push repo-status гейты (branch-not-main) by design, только файловые'
    for job in ('change-scope', 'engine-env', 'engine', 'ops-smoke-parse', 'frontend'):
        block = _job_block(text, job)
        assert "if: github.event_name != 'push' || github.ref != 'refs/heads/main'" in block, job
    for job in ('integration', 'e2e-regression'):
        block = _job_block(text, job)
        assert "github.event_name != 'push'" in block and "mode == 'full'" in block, job


def test_nightly_schedule_triggers_full_gate():
    text = _ci_text()
    assert 'workflow_dispatch' in text
    assert re.search(r'(?m)^\s*-\s*cron:\s*.\S+', text), 'nightly cron (full suite) missing'


def test_ops_smoke_job_parses_script_without_running_it():
    text = _ci_text()
    block = _job_block(text, 'ops-smoke-parse')
    assert 'windows-latest' in block
    assert "'*.ps1'" in block, 'CI должен проверять все scripts/*.ps1 (ASCII/no-BOM + dry parse)'
    assert 'Parser::ParseFile' in block, 'CI должен только парсить скрипты (dry parse)'
    assert not re.search(r'-File\s+[^\n]*\.ps1', block), 'CI не должен запускать .ps1-скрипты'


def test_ci_constraints_pin_known_good_api_stack():
    """Регрессия 2026-12-04: unpinned nicegui подтянул httpx2-2.18.0 и уронил все TestClient-тесты
    (fastapi telemetry get_logger TypeError). ci-constraints.txt обязан пинить стек."""
    import os as _os
    path = _os.path.join(ROOT, 'ci-constraints.txt')
    assert _os.path.isfile(path), 'ci-constraints.txt обязателен для воспроизводимого CI'
    text = io.open(path, encoding='utf-8').read()
    for pin in ('httpx2==2.17.1', 'fastapi==0.165.1', 'starlette==1.10.0', 'httpx==0.29.0', 'pytest==9.2.0'):
        assert pin in text, 'ci-constraints.txt: нет пина %s' % pin


def test_auto_rebase_workflow_keeps_pr_branches_on_main():
    """PR-ветки заливаются в main вручную через панель (single-writer + OTP), поэтому
    отстают от main и ловят конфликты. auto-rebase.yml должен перебазировать головы
    открытых PR на main при push в main, не трогая main, с force-with-lease."""
    path = os.path.join(ROOT, '.github', 'workflows', 'auto-rebase.yml')
    assert os.path.isfile(path), 'auto-rebase.yml missing'
    text = io.open(path, encoding='utf-8', newline='').read().replace('\r\n', '\n')
    assert 'contents: write' in text, 'нужен write для push в PR-ветки'
    assert re.search(r'(?m)^\s*branches:\s*\[main\]', text), 'триггер push в main'
    assert 'git rebase origin/main' in text
    assert 'git push --force-with-lease origin' in text, 'force-with-lease обязателен'
    assert 'git rebase --abort' in text, 'при конфликте — abort и skip'
    assert '--base main' in text, 'только PR в main'
