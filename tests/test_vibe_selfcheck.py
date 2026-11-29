"""lane26 R-092: тесты vibe self-check (core/vibe/selfcheck.py).

Инъекции: worktree_factory (вместо git worktree), launcher (вместо sandbox/subprocess).
"""
import os
import shutil

import pytest

import patch_engine
from core.vibe import selfcheck
from core.vibe.selfcheck import SelfCheck


@pytest.fixture(autouse=True)
def _preview_ok(monkeypatch):
    monkeypatch.setattr(patch_engine, 'preview_patch', lambda p: {'success': True, 'operations': []})


@pytest.fixture()
def wt_env(tmp_path):
    wt = tmp_path / 'wt'
    (wt / 'tests').mkdir(parents=True)
    (wt / 'tests' / 'test_vibe_loop.py').write_text('# stub\n')
    (wt / 'tests' / 'test_sandbox_core.py').write_text('# stub\n')
    (wt / 'tests' / 'test_demo.py').write_text('# stub\n')
    tmp = str(tmp_path)
    made = {}

    def factory(base_dir):
        made['called'] = True
        return str(wt), tmp

    def cleanup(wt_, tmp_, base_dir):
        made['cleaned'] = True

    return factory, cleanup, made, str(wt)


def _patch(targets):
    return {'patch_id': 'vibe-test', 'operations': [{'type': 'create', 'target_file': t, 'content': 'x = 1\n'} for t in targets]}


def test_run_pass_python(wt_env):
    factory, cleanup, made, wt = wt_env
    calls = []

    def launcher(argv, cwd=None, timeout=None):
        calls.append(argv)
        return 0

    sc = SelfCheck(base_dir='/tmp', worktree_factory=factory, cleanup=cleanup, launcher=launcher)
    r = sc.run(_patch(['core/demo.py']))
    assert r['success'] and r['verdict'] == 'pass' and r['reasons'] == []
    assert made.get('called') and made.get('cleaned')
    assert any('pytest' in a[2] for a in calls)
    assert r['checks'].get('tests_rc') == 0
    assert r['checks'].get('apply_rc') == 0


def test_run_fail_tests(wt_env):
    factory, cleanup, made, wt = wt_env

    def launcher(argv, cwd=None, timeout=None):
        return 1 if 'pytest' in argv else 0

    sc = SelfCheck(base_dir='/tmp', worktree_factory=factory, cleanup=cleanup, launcher=launcher)
    r = sc.run(_patch(['core/demo.py']))
    assert not r['success'] and r['verdict'] == 'fail'
    assert any('pytest' in x for x in r['reasons'])


def test_run_fail_apply(wt_env):
    factory, cleanup, made, wt = wt_env

    def launcher(argv, cwd=None, timeout=None):
        return 1  # worker apply упал

    sc = SelfCheck(base_dir='/tmp', worktree_factory=factory, cleanup=cleanup, launcher=launcher)
    r = sc.run(_patch(['core/demo.py']))
    assert r['verdict'] == 'fail' and any('apply' in x for x in r['reasons'])


def test_run_frontend_typecheck_fail(wt_env):
    factory, cleanup, made, wt = wt_env

    def launcher(argv, cwd=None, timeout=None):
        return 1 if 'typecheck' in ' '.join(argv) else 0

    sc = SelfCheck(base_dir='/tmp', worktree_factory=factory, cleanup=cleanup, launcher=launcher)
    r = sc.run(_patch(['src/components/x.ts']))
    assert r['verdict'] == 'fail' and any('typecheck' in x for x in r['reasons'])
    assert 'tests_rc' not in r['checks']  # python не менялся → тесты не гоняем


def test_run_fail_closed_no_operations(wt_env):
    factory, cleanup, made, wt = wt_env
    sc = SelfCheck(base_dir='/tmp', worktree_factory=factory, cleanup=cleanup,
                   launcher=lambda argv, cwd=None, timeout=None: 0)
    r = sc.run({'patch_id': 'x'})
    assert r['verdict'] == 'fail' and not r['success']
    assert any('fail-closed' in x or 'operations' in x for x in r['reasons'])
    assert not made.get('called')  # worktree даже не создавали


def test_run_fail_closed_worktree_error():
    def factory(base_dir):
        raise RuntimeError('git worktree failed')
    sc = SelfCheck(base_dir='/tmp', worktree_factory=factory, cleanup=lambda *a: None,
                   launcher=lambda argv, cwd=None, timeout=None: 0)
    r = sc.run(_patch(['core/demo.py']))
    assert r['verdict'] == 'fail' and any('fail-closed' in x for x in r['reasons'])


def test_status_remembers_last_verdict(wt_env):
    factory, cleanup, made, wt = wt_env
    sc = SelfCheck(base_dir='/tmp', worktree_factory=factory, cleanup=cleanup,
                   launcher=lambda argv, cwd=None, timeout=None: 0)
    sc.run(_patch(['core/demo.py']))
    st = sc.status()
    assert st.get('verdict') == 'pass' and 'duration_ms' in st


def test_worker_apply_ok_and_fail(tmp_path, monkeypatch):
    pf = tmp_path / 'p.json'
    pf.write_text('{"patch_id": "t", "operations": []}', encoding='utf-8')
    monkeypatch.setattr(patch_engine, 'apply_patch', lambda p: {'success': True})
    assert selfcheck.worker_apply(str(tmp_path), str(pf)) == 0
    monkeypatch.setattr(patch_engine, 'apply_patch', lambda p: {'success': False, 'error': 'boom'})
    assert selfcheck.worker_apply(str(tmp_path), str(pf)) == 1


def test_loop_prod_hook_uses_selfcheck():
    # продакшн-путь get_vibe_loop() подключает SelfCheck; прямой VibeLoop() без self_check — обратная совместимость
    from core.vibe import loop as loop_mod
    import inspect
    src = inspect.getsource(loop_mod.get_vibe_loop)
    assert '_default_self_check' in src
    loop = loop_mod.VibeLoop(llm=lambda *a, **k: '', router=lambda *a, **k: {}, base_dir='/tmp')
    assert loop._self_check is None  # дефолт не ломает старые тесты: _self_check_patch уйдёт в _test_apply


def test_target_tests_heuristic(tmp_path):
    tests = tmp_path / 'tests'
    tests.mkdir()
    for n in ('test_voice_loop.py', 'test_voice_tts.py', 'test_sandbox_core.py', 'test_other.py'):
        (tests / n).write_text('#\n')
    got = selfcheck._target_tests(['core/voice/loop.py'], str(tests))
    assert 'test_voice_loop.py' in got and 'test_sandbox_core.py' in got
    assert 'test_other.py' not in got
