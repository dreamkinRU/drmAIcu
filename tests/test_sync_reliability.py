# -*- coding: utf-8 -*-
"""R-007 / GIT-01 (Lane C): надёжность Sync — branch/upstream identity (fail closed на detached HEAD и без upstream), верификация push (upstream == HEAD), advisory lock через публичный run_git."""
import os
import subprocess

import pytest


def make_repo(path):
    os.makedirs(path)

    def git(*args):
        subprocess.run(['git', *args], cwd=path, check=True, capture_output=True)

    git('init', '-b', 'main')
    git('config', 'user.name', 'tester')
    git('config', 'user.email', 'tester@example.com')
    with open(os.path.join(path, 'README.md'), 'w', encoding='utf-8') as f:
        f.write('hi\n')
    git('add', '-A')
    git('commit', '-m', 'init')
    return path


def make_remote_with_upstream(tmp_path):
    remote = str(tmp_path / 'remote.git')
    subprocess.run(['git', 'init', '--bare', '-b', 'main', remote], check=True, capture_output=True)
    repo = make_repo(str(tmp_path / 'repo'))
    subprocess.run(['git', 'remote', 'add', 'origin', remote], cwd=repo, check=True, capture_output=True)
    subprocess.run(['git', 'push', '-u', 'origin', 'main'], cwd=repo, check=True, capture_output=True)
    return repo, remote


def test_sync_fails_closed_on_detached_head(tmp_path):
    from plugins.repos import repos_service
    repo, remote = make_remote_with_upstream(tmp_path)
    subprocess.run(['git', 'checkout', '--detach', 'HEAD'], cwd=repo, check=True, capture_output=True)
    res = repos_service.repo_sync(repo, 'msg')
    assert res['ok'] is False
    assert 'detached' in res['error']
    assert not any(s['step'] == 'push' for s in res['steps'])
    out = subprocess.run(['git', 'log', '--oneline', '-1'], cwd=remote, capture_output=True, text=True)
    assert 'msg' not in out.stdout


def test_sync_fails_closed_without_upstream(tmp_path):
    from plugins.repos import repos_service
    remote = str(tmp_path / 'remote.git')
    subprocess.run(['git', 'init', '--bare', '-b', 'main', remote], check=True, capture_output=True)
    repo = make_repo(str(tmp_path / 'repo'))
    subprocess.run(['git', 'remote', 'add', 'origin', remote], cwd=repo, check=True, capture_output=True)
    res = repos_service.repo_sync(repo, 'msg')
    assert res['ok'] is False
    assert 'upstream' in res['error']
    assert not any(s['step'] == 'push' for s in res['steps'])


def test_sync_records_identity_and_verifies_push(tmp_path):
    from plugins.repos import repos_service
    repo, remote = make_remote_with_upstream(tmp_path)
    with open(os.path.join(repo, 'f.txt'), 'w', encoding='utf-8') as f:
        f.write('x\n')
    res = repos_service.repo_sync(repo, 'feat: reliability')
    assert res['ok'], res
    assert res['branch'] == 'main' and res['upstream'] == 'origin/main'
    steps = {s['step']: s for s in res['steps']}
    assert steps['identity']['ok'] is True and steps['identity']['branch'] == 'main'
    assert steps['identity_after_pull']['branch'] == 'main'
    assert steps['push_verified']['ok'] is True
    assert steps['push_verified']['head'] == steps['push_verified']['upstream_sha']
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=repo, capture_output=True, text=True).stdout.strip()
    assert steps['push_verified']['head'] == head[:12]


def test_advisory_lock_blocks_mutating_git_via_run_git(tmp_path, monkeypatch):
    import sys
    from plugins.repos import git_service
    repo = make_repo(str(tmp_path / 'repo'))
    real_lock = git_service.repo_operation_lock
    monkeypatch.setattr(git_service, 'repo_operation_lock',
                        lambda p, timeout=None: real_lock(p, timeout=0.25))
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    holder_code = (
        "import sys, time\n"
        "from plugins.repos.git_service import repo_operation_lock\n"
        "with repo_operation_lock(sys.argv[1], timeout=10):\n"
        "    print('HELD', flush=True)\n"
        "    time.sleep(3)\n"
    )
    env = os.environ.copy()
    env['PYTHONPATH'] = root + os.pathsep + env.get('PYTHONPATH', '')
    holder = subprocess.Popen([sys.executable, '-c', holder_code, repo], cwd=root, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        assert holder.stdout.readline().strip() == 'HELD'
        with pytest.raises(git_service.GitCommandRejected, match='busy'):
            git_service.run_git(['add', '-A'], cwd=repo)
    finally:
        holder.wait(timeout=10)
        holder.stdout.close()
    r = git_service.run_git(['add', '-A'], cwd=repo)
    assert r['ok'] is True


def test_sync_aborts_when_snapshot_changed_between_preview_and_sync(tmp_path):
    from plugins.repos import repos_service
    repo, _remote = make_remote_with_upstream(tmp_path)
    with open(os.path.join(repo, 'new.txt'), 'w', encoding='utf-8') as f:
        f.write('approved\n')
    preview = repos_service.repo_sync_preview(repo)
    assert preview['ok']
    with open(os.path.join(repo, 'new.txt'), 'w', encoding='utf-8') as f:
        f.write('changed behind the back\n')
    res = repos_service.repo_sync(repo, 'must not commit', preview['snapshot'])
    assert res['ok'] is False and res['snapshot_changed'] is True
    out = subprocess.run(['git', 'log', '-1', '--format=%s'], cwd=repo, capture_output=True, text=True).stdout.strip()
    assert out == 'init'
