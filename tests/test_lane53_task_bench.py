# -*- coding: utf-8 -*-
"""lane53 R-173 TASK-BENCH (issue #202, WAVE-9 §9.4): tests core/vibe/bench.py + data/bench/tasks.json.

- tasks.json валиден: 20 задач, unique ids, kinds, prompts, expect; fail-closed load (unknown schema/owner/dup/bad kind);
- fake-LLM ответы: bench считает verdict per-task и success rate; метрики bench.task.*/bench.success_rate пишутся в obs;
- worktree временный и чистится (cleanup в finally, даже при exception); запись вне worktree = 0 (git status до/после);
- fail-closed: таймаут/ошибка модели → задача fail, bench идёт дальше; unsafe target (../) → fail до apply;
- алерт bench.alert (critical) при success_rate < 0.9; no-cloud router (cloud → forced local);
- CLI: dry-run read-only (без worktree), --run с невалидным tasks → exit 2.

Запуск: python -m pytest tests/test_lane53_task_bench.py -q
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core import obs as _obs  # noqa: E402
from core import vibe as _vibe  # noqa: E402
from core.vibe import bench as _bench  # noqa: E402

HAVE_GIT = shutil.which('git') is not None
needs_git = pytest.mark.skipif(not HAVE_GIT, reason='git-бинарник не найден в PATH')


@pytest.fixture(autouse=True)
def _clean():
    _obs.reset()
    _vibe.reset_cache()
    yield
    _vibe.reset_cache()
    _obs.reset()


@pytest.fixture()
def spec():
    sp, err = _bench.load_tasks(BASE)
    assert err is None, err
    return sp


class FakeSkills:
    def list_skills(self):
        return []

    def get(self, name):
        return None


def make_git_repo(tmp_path):
    repo = str(tmp_path / 'repo')
    os.makedirs(repo)

    def g(*args):
        subprocess.run(['git'] + list(args), cwd=repo, check=True, capture_output=True)

    g('init', '-b', 'main')
    g('config', 'user.name', 'bench-tester')
    g('config', 'user.email', 'bench@example.com')
    g('config', 'commit.gpgsign', 'false')
    with open(os.path.join(repo, 'README.md'), 'w', encoding='utf-8') as f:
        f.write('fake repo for bench\n')
    g('add', '-A')
    g('commit', '-m', 'init')
    return repo


def make_fake_llm(tasks, fail_ids=(), unsafe=False, empty=False):
    """fake-LLM: по prompt находит задачу и возвращает JSON-патч, закрывающий её expect."""
    def llm(prompt, model=None, provider=None):
        for t in tasks:
            if t['prompt'][:60] in prompt:
                if t['id'] in fail_ids:
                    raise RuntimeError('model timeout (fake fallback exhausted)')
                if unsafe:
                    return json.dumps({'patch_id': 'p-' + t['id'], 'operations': [
                        {'type': 'create', 'target_file': '../evil.py', 'full_file_content': 'x = 1\n'}]})
                if empty:
                    return json.dumps({'patch_id': 'p-' + t['id'], 'operations': [
                        {'type': 'create', 'target_file': 'bench_scratch/nothing.py', 'full_file_content': 'x\n'}]})
                ops = []
                exp = t.get('expect') or {}
                contains = exp.get('contains') or {}
                for f in exp.get('files') or []:
                    content = '\n'.join(contains.get(f) or ['marker']) + '\n'
                    ops.append({'type': 'create', 'target_file': f, 'full_file_content': content})
                return json.dumps({'patch_id': 'bench-' + t['id'], 'operations': ops})
        raise RuntimeError('no task matched prompt')
    return llm


def make_apply_worker(made, rc=0):
    """fake worker-apply: применяет patch in-process внутри fake worktree (create/full_replace/search_and_replace)."""
    def apply(wt, patch_path, timeout):
        made['applied'] = made.get('applied', 0) + 1
        if rc != 0:
            return rc
        with open(patch_path, 'r', encoding='utf-8') as f:
            patch = json.load(f)
        for op in patch.get('operations') or []:
            t = str(op.get('target_file') or '')
            p = os.path.join(wt, t)
            d = os.path.dirname(p)
            if d:
                os.makedirs(d, exist_ok=True)
            if op.get('type') == 'search_and_replace':
                cur = ''
                if os.path.isfile(p):
                    with open(p, 'r', encoding='utf-8') as fh:
                        cur = fh.read()
                find = op.get('find') or ''
                rep = op.get('replace') or ''
                cur = cur.replace(find, rep) if (find and find in cur) else (cur + '\n' + rep)
                with open(p, 'w', encoding='utf-8') as fh:
                    fh.write(cur)
            else:
                with open(p, 'w', encoding='utf-8') as fh:
                    fh.write(op.get('full_file_content') or op.get('content') or '')
        return 0
    return apply


def make_factory(tmp_root, made):
    def factory(base_dir):
        made['created'] = made.get('created', 0) + 1
        tmp = tempfile.mkdtemp(prefix='bench-task-', dir=str(tmp_root))
        wt = os.path.join(tmp, 'wt')
        os.makedirs(wt)
        return wt, tmp

    def cleanup(wt, tmp, base_dir):
        made['cleaned'] = made.get('cleaned', 0) + 1
        shutil.rmtree(tmp, ignore_errors=True)

    return factory, cleanup


def make_bench(base_dir, tmp_root, made, tasks, **over):
    factory, cleanup = make_factory(tmp_root, made)
    kw = dict(
        base_dir=base_dir,
        llm=make_fake_llm(tasks),
        router=lambda t: {'model': 'fake-coder', 'provider': 'ollama', 'reason': 'test route'},
        skills=FakeSkills(),
        worktree_factory=factory,
        cleanup=cleanup,
        apply_worker=make_apply_worker(made),
        tests_runner=lambda wt, files, timeout: 0,
        preview=lambda p: {'success': True, 'operations': p.get('operations', [])},
        pipeline_self_check=lambda p: {'success': True, 'verdict': 'pass', 'reasons': []},
    )
    kw.update(over)
    return _bench.TaskBench(**kw)


# ---------------------------------------------------------------- tasks.json

def test_tasks_json_valid_20(spec):
    tasks = spec['tasks']
    assert len(tasks) == 20 == _bench.EXPECTED_TASKS
    assert spec['threshold'] == 0.9 == _bench.SUCCESS_THRESHOLD_DEFAULT
    ids = [t['id'] for t in tasks]
    assert len(set(ids)) == 20
    for t in tasks:
        assert _bench.validate_task(t) is None
        assert t['kind'] in _bench.TASK_KINDS
        assert len(t['prompt'].strip()) >= 10
        for f in (t.get('expect') or {}).get('files') or []:
            assert _bench._safe_rel(f)
    assert os.path.isfile(_bench.tasks_path(BASE))


def test_load_tasks_fail_closed(tmp_path):
    good, err = _bench.load_tasks(BASE)
    assert err is None and good
    p = tmp_path / 'tasks.json'
    raw = json.loads(open(_bench.tasks_path(BASE), encoding='utf-8').read())

    bad = dict(raw, schema_version=99)
    p.write_text(json.dumps(bad), encoding='utf-8')
    _, err = _bench.load_tasks(BASE, str(p))
    assert err and 'UNKNOWN_SCHEMA' in err

    bad = dict(raw, owner='someone/else')
    p.write_text(json.dumps(bad), encoding='utf-8')
    _, err = _bench.load_tasks(BASE, str(p))
    assert err and 'BAD_OWNER' in err

    dup = json.loads(json.dumps(raw))
    dup['tasks'][1]['id'] = dup['tasks'][0]['id']
    p.write_text(json.dumps(dup), encoding='utf-8')
    _, err = _bench.load_tasks(BASE, str(p))
    assert err and 'duplicate' in err

    badkind = json.loads(json.dumps(raw))
    badkind['tasks'][0]['kind'] = 'rm_rf'
    p.write_text(json.dumps(badkind), encoding='utf-8')
    _, err = _bench.load_tasks(BASE, str(p))
    assert err and 'bad kind' in err

    badexp = json.loads(json.dumps(raw))
    badexp['tasks'][0]['expect']['files'] = ['../escape.py']
    p.write_text(json.dumps(badexp), encoding='utf-8')
    _, err = _bench.load_tasks(BASE, str(p))
    assert err and 'expect.files' in err

    p.write_text('{not json', encoding='utf-8')
    _, err = _bench.load_tasks(BASE, str(p))
    assert err and 'CORRUPT' in err

    _, err = _bench.load_tasks(BASE, str(tmp_path / 'nope.json'))
    assert err and 'MISSING' in err


def test_safe_rel():
    assert _bench._safe_rel('a/b.py') and _bench._safe_rel('README.md')
    for bad in ('', '../x', '/abs/x', 'a\\b', 'C:/x', 'a//b', 'a/./b', 'a/../b', None, 5):
        assert not _bench._safe_rel(bad), bad


def test_force_local_route():
    r = _bench.force_local_route({'model': 'm', 'provider': 'ollama', 'reason': 'matrix'})
    assert r['provider'] == 'ollama' and 'no-cloud' in r['reason']
    r = _bench.force_local_route({'model': 'groq-x', 'provider': 'groq', 'reason': 'matrix'})
    assert r['provider'] in _bench._FALLBACK_LOCAL_PROVIDERS and r['provider'] != 'groq'
    assert 'no-cloud' in r['reason'] and 'groq' in r['reason']
    r = _bench.force_local_route(None)
    assert r['provider'] in _bench._FALLBACK_LOCAL_PROVIDERS


# ---------------------------------------------------------------- bench run (fake-LLM)

@needs_git
def test_bench_all_pass_metrics_and_cleanup(spec, tmp_path):
    repo = make_git_repo(tmp_path)
    made = {}
    bench = make_bench(repo, tmp_path, made, spec['tasks'])
    rep = bench.run_bench(tasks=spec['tasks'], threshold=spec['threshold'])
    assert rep['success'] is True and rep['ok'] is True
    assert rep['total'] == 20 and rep['passed'] == 20 and rep['failed'] == 0
    assert rep['success_rate'] == 1.0 and rep['threshold'] == 0.9
    assert all(t['verdict'] == 'pass' and t['success'] for t in rep['tasks'])
    assert all(t['run_id'] for t in rep['tasks'])
    # worktree временный: создано/очищено по 20, утечек нет
    assert made.get('created') == 20 and made.get('cleaned') == 20 and made.get('applied') == 20
    # запись вне worktree = 0 (git status до/после чистый)
    assert rep['repo_writes_outside_worktree'] == 0
    r = subprocess.run(['git', '-C', repo, 'status', '--porcelain'], capture_output=True, text=True)
    assert r.stdout.strip() == ''
    # метрики OBS-01: per-task + success_rate + события, алерта нет
    snap = _obs.snapshot_metrics()
    assert snap['gauges'].get('bench.success_rate') == 1.0
    counters = snap['counters']
    assert counters.get('bench.runs') == 1
    assert counters.get('bench.passed') == 20 and counters.get('bench.failed') == 0
    pass_keys = [k for k in counters if k.startswith('bench.task.pass:')]
    run_keys = [k for k in counters if k.startswith('bench.task.run:')]
    assert len(pass_keys) == 20 and len(run_keys) == 20
    assert 'bench.task.t01.duration_ms' in snap['gauges']
    kinds = {e['kind'] for e in _obs.query(limit=500)}
    assert 'bench.task' in kinds and 'bench.run' in kinds
    assert 'bench.alert' not in kinds and 'bench.alerts' not in counters


@needs_git
def test_bench_partial_fail_alert_below_90(spec, tmp_path):
    repo = make_git_repo(tmp_path)
    made = {}
    tasks = spec['tasks']
    fail_ids = {'t03', 't07', 't11', 't20'}  # 4 fail → 16/20 = 0.8 < 0.9
    bench = make_bench(repo, tmp_path, made, tasks,
                       llm=make_fake_llm(tasks, fail_ids=fail_ids))
    rep = bench.run_bench(tasks=tasks, threshold=spec['threshold'])
    assert rep['success'] is True and rep['ok'] is False
    assert rep['passed'] == 16 and rep['failed'] == 4 and rep['success_rate'] == 0.8
    failed = {t['id']: t for t in rep['tasks'] if t['verdict'] == 'fail'}
    assert set(failed) == fail_ids
    assert all(any('pipeline failed' in r for r in t['reasons']) for t in failed.values())
    # bench не падает на fail-closed задачах, worktree всё равно чистится
    assert made.get('cleaned') == 20
    # алерт при < 90%
    snap = _obs.snapshot_metrics()
    assert snap['gauges'].get('bench.success_rate') == 0.8
    assert snap['counters'].get('bench.alerts') == 1
    alerts = [e for e in _obs.query(limit=500, kind='bench.alert')]
    assert alerts and alerts[0]['level'] == 'critical' and alerts[0]['fields'].get('success_rate') == 0.8


@needs_git
def test_bench_all_fail_still_completes(spec, tmp_path):
    repo = make_git_repo(tmp_path)
    made = {}
    tasks = spec['tasks']
    bench = make_bench(repo, tmp_path, made, tasks,
                       llm=make_fake_llm(tasks, fail_ids={t['id'] for t in tasks}))
    rep = bench.run_bench(tasks=tasks, threshold=spec['threshold'])
    assert rep['success'] is True and rep['ok'] is False and rep['success_rate'] == 0.0
    assert rep['failed'] == 20 and made.get('cleaned') == 20
    assert any(e['kind'] == 'bench.alert' for e in _obs.query(limit=500))


@needs_git
def test_bench_apply_fail_verdict(spec, tmp_path):
    repo = make_git_repo(tmp_path)
    made = {}
    bench = make_bench(repo, tmp_path, made, spec['tasks'],
                       apply_worker=make_apply_worker(made, rc=1))
    rep = bench.run_bench(tasks=spec['tasks'], threshold=spec['threshold'])
    assert rep['passed'] == 0 and rep['ok'] is False
    assert all(any('apply in worktree failed' in r for r in t['reasons']) for t in rep['tasks'])
    assert made.get('cleaned') == 20


@needs_git
def test_bench_expect_missing_fails(spec, tmp_path):
    repo = make_git_repo(tmp_path)
    made = {}
    bench = make_bench(repo, tmp_path, made, spec['tasks'],
                       llm=make_fake_llm(spec['tasks'], empty=True))
    rep = bench.run_bench(tasks=spec['tasks'], threshold=spec['threshold'])
    assert rep['passed'] == 0
    assert all(any('expect missing file' in r for r in t['reasons']) for t in rep['tasks'])


@needs_git
def test_bench_unsafe_target_refused_before_apply(spec, tmp_path):
    repo = make_git_repo(tmp_path)
    made = {}
    bench = make_bench(repo, tmp_path, made, spec['tasks'],
                       llm=make_fake_llm(spec['tasks'], unsafe=True))
    rep = bench.run_bench(tasks=spec['tasks'][:3], threshold=spec['threshold'])
    assert rep['passed'] == 0
    assert all(any('unsafe target refused' in r for r in t['reasons']) for t in rep['tasks'])
    assert made.get('applied') in (None, 0)  # apply не вызывался — fail-closed
    assert made.get('cleaned') == 3


@needs_git
def test_bench_cleanup_on_apply_exception(spec, tmp_path):
    repo = make_git_repo(tmp_path)
    made = {}

    def boom(wt, patch_path, timeout):
        raise RuntimeError('worker crashed')

    bench = make_bench(repo, tmp_path, made, spec['tasks'][:2], apply_worker=boom)
    rep = bench.run_bench(tasks=spec['tasks'][:2], threshold=spec['threshold'])
    assert rep['failed'] == 2
    assert all(any('bench error (fail-closed)' in r for r in t['reasons']) for t in rep['tasks'])
    assert made.get('cleaned') == 2  # finally-cleanup даже при исключении


@needs_git
def test_bench_no_cloud_router_forced_local(spec, tmp_path):
    repo = make_git_repo(tmp_path)
    made = {}
    bench = make_bench(repo, tmp_path, made, spec['tasks'],
                       router=lambda t: {'model': 'groq-large', 'provider': 'groq', 'reason': 'matrix suggested cloud'})
    rep = bench.run_bench(tasks=spec['tasks'][:1], threshold=spec['threshold'])
    route = rep['tasks'][0]['route']
    assert route['provider'] != 'groq'
    assert route['provider'] in _bench._FALLBACK_LOCAL_PROVIDERS
    assert 'no-cloud' in route['reason']


@needs_git
def test_bench_invalid_tasks_no_run(tmp_path):
    made = {}
    factory, cleanup = make_factory(tmp_path, made)
    bench = _bench.TaskBench(base_dir=str(tmp_path),  # нет data/bench/tasks.json
                             worktree_factory=factory, cleanup=cleanup)
    rep = bench.run_bench()
    assert rep['success'] is False and rep['code'] == 'invalid_tasks'
    assert 'MISSING' in rep['error'] and rep['total'] == 0
    assert not made.get('created')  # worktree не создавались


# ---------------------------------------------------------------- CLI

def test_cli_dry_run_read_only(spec, monkeypatch, capsys):
    class _Boom:
        def __init__(self, *a, **k):
            raise AssertionError('dry-run не должен создавать TaskBench/worktree')

    monkeypatch.setattr(_bench, 'TaskBench', _Boom)
    rc = _bench.main([])
    out = capsys.readouterr().out
    rep = json.loads(out)
    assert rc == 0 and rep['success'] and rep['dry_run'] is True
    assert rep['count'] == 20 and rep['expected'] == 20 and rep['threshold'] == 0.9
    assert [t['id'] for t in rep['tasks']] == ['t%02d' % i for i in range(1, 21)]


def test_cli_dry_run_invalid_tasks_exit2(tmp_path, capsys):
    p = tmp_path / 'bad.json'
    p.write_text(json.dumps({'schema_version': 99, 'owner': 'core/vibe/bench', 'tasks': []}), encoding='utf-8')
    rc = _bench.main(['--tasks', str(p)])
    rep = json.loads(capsys.readouterr().out)
    assert rc == 2 and rep['success'] is False and 'UNKNOWN_SCHEMA' in rep['error']


def test_cli_run_invalid_tasks_exit2_no_bench(tmp_path, monkeypatch, capsys):
    p = tmp_path / 'bad.json'
    p.write_text('{corrupt', encoding='utf-8')

    class _Boom:
        def __init__(self, *a, **k):
            raise AssertionError('невалидный tasks.json — bench не стартует')

    monkeypatch.setattr(_bench, 'TaskBench', _Boom)
    rc = _bench.main(['--tasks', str(p), '--run'])
    rep = json.loads(capsys.readouterr().out)
    assert rc == 2 and rep['code'] == 'invalid_tasks' and 'CORRUPT' in rep['error']


def test_alert_rule_constant():
    rule = dict(_bench.BENCH_ALERT_RULE)
    assert rule['metric'] == 'bench.success_rate' and rule['op'] == 'lt'
    assert rule['threshold'] == 0.9 and rule['severity'] == 'critical' and rule['enabled'] is True
