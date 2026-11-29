# -*- coding: utf-8 -*-
"""Lane9 AUTO (issue #124, R-064 AUTO-01): core/vibe/auto.py — автономный долгий цикл поверх
vibe + council + checkpoint: план → шаги → self-check → продолжение; kill-switch, лимиты
(max_tasks/max_hours/max_tasks_per_hour), метрика auto_loop_tasks_per_hour, journal,
CRITICAL-шаг только со single-use token (fail closed без него), council (R-057) для спорных шагов,
checkpoint после каждого шага — kill -9 → resume продолжает цикл.

Все внешние зависимости (VibeLoop/LLM/council) — моки/deterministic fixtures, без реальных моделей.
"""
import json
import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import obs as _obs  # noqa: E402
from core import vibe as _vibe  # noqa: E402
from core.vibe import auto as _auto  # noqa: E402
from core.vibe import loop as _loop  # noqa: E402

PATCH_OK = {'patch_id': 'vibe-t', 'operations': [
    {'target_file': 'tools/notes.txt', 'type': 'full_replace', 'full_file_content': 'hello'}]}
PATCH_CRIT = {'patch_id': 'vibe-c', 'operations': [
    {'target_file': 'main.py', 'type': 'full_replace', 'full_file_content': 'x = 1'}]}

ROUTE = {'model': 'qwen-coder', 'provider': 'ollama', 'reason': 'test route'}


def make_vibe_loop(tmp_path, llm=None, preview_ok=True, apply_result=None):
    state = {'llm_calls': [], 'applied': []}

    def _llm(prompt, model=None, provider=None):
        state['llm_calls'].append(prompt)
        return llm(prompt) if callable(llm) else (llm or json.dumps(PATCH_OK))

    def _apply(patch):
        state['applied'].append(patch.get('patch_id'))
        return apply_result if apply_result is not None else {'success': True, 'report': {'files': ['x']}}

    lp = _loop.VibeLoop(
        llm=_llm,
        router=lambda t: dict(ROUTE),
        skills=None,
        gateway=lambda cid, params, token=None: {'success': True},
        preview=lambda p: {'success': preview_ok, 'operations': p.get('operations', [])} if preview_ok else {'success': False, 'error': 'tsc: type error'},
        test_apply=lambda p: {'success': preview_ok, 'message': 'ok' if preview_ok else 'fail'},
        apply=_apply,
        base_dir=str(tmp_path),
    )
    lp._test_state = state
    return lp


def make_auto(tmp_path, vloop, planner=None, council_fn=None, now_fn=None, **kw):
    return _auto.AutoLoop(
        loop=vloop,
        planner=planner if planner is not None else (lambda task: json.dumps(['шаг один', 'шаг два'])),
        council_fn=council_fn,
        base_dir=os.path.join(str(tmp_path), 'auto'),
        now_fn=now_fn,
        **kw,
    )


@pytest.fixture(autouse=True)
def _clean(tmp_path):
    _obs.reset()
    _vibe.reset_cache()
    yield tmp_path
    _vibe.reset_cache()
    _auto.set_auto_loop(None)


def test_parse_str_array_and_plan_fallback(tmp_path):
    assert _auto.parse_str_array('вот ["a", "b"] еще', 10) == ['a', 'b']
    assert _auto.parse_str_array('нет массива', 10) is None
    assert _auto.parse_str_array('[1, 2]', 10) is None
    vlp = make_vibe_loop(tmp_path)
    a = make_auto(tmp_path, vlp, planner=lambda t: 'мусор без json')
    assert a._plan('задача. еще одна. третья', 10) == ['задача.', 'еще одна.', 'третья']
    a2 = make_auto(tmp_path, vlp, planner=lambda t: ['только одна'])
    assert a2._plan('что угодно', 10) == ['только одна']


def test_start_runs_all_steps_done_and_metrics(tmp_path):
    vlp = make_vibe_loop(tmp_path)
    a = make_auto(tmp_path, vlp, planner=lambda t: json.dumps(['обнови tools/notes.txt', 'покажи статус']))
    r = a.start('два шага', apply=True)
    assert r['success'] is True
    cycle = r['cycle']
    assert cycle['status'] == 'done'
    assert len(cycle['plan']) == 2
    assert all(s['status'] == 'done' for s in cycle['plan'])
    assert cycle['counters']['tasks_done'] == 2
    assert vlp._test_state['applied'] == ['vibe-t', 'vibe-t']
    m = a.metrics()
    assert m['auto_loop_tasks_per_hour'] == 2
    assert m['counters']['tasks_total'] == 2 and m['counters']['cycles_done'] == 1
    kinds = {e['kind'] for e in a.journal(limit=50)}
    assert {'vibe.auto.start', 'vibe.auto.plan', 'vibe.auto.task', 'vibe.auto.step', 'vibe.auto.done'} <= kinds
    cp = a.get_checkpoint(cycle['cycle_id'])
    assert cp and cp['run_id'] == cycle['cycle_id'] and cp['state']['cycle']['status'] == 'done'
    st = a.status()
    assert st['cycles_total'] == 1 and st['active'] == [] and st['checkpoints'] == 1
    snap = _obs.snapshot_metrics()
    assert snap['gauges'].get('auto_loop_tasks_per_hour') == 2
    assert snap['counters'].get('auto_loop.tasks') == 2


def test_kill_switch_stops_cycle_between_steps(tmp_path):
    vlp = make_vibe_loop(tmp_path)
    a = make_auto(tmp_path, vlp, planner=lambda t: json.dumps(['s1', 's2', 's3']))
    orig_run = vlp.run

    def run_and_stop(request, **kw):
        r = orig_run(request, **kw)
        a.stop(r['run']['run_id'] and a.list_cycles()[0]['cycle_id'])
        return r

    vlp.run = run_and_stop
    r = a.start('три шага')
    assert r['success'] is False and r['code'] == 'killed'
    cycle = r['cycle']
    assert cycle['status'] == 'killed' and cycle['kill_switch'] is True
    assert cycle['plan'][0]['status'] == 'done'
    assert cycle['plan'][1]['status'] == 'pending'
    kinds = {e['kind'] for e in a.journal(limit=50)}
    assert 'vibe.auto.kill' in kinds
    assert a.stop(cycle['cycle_id'])['code'] == 'bad_status'
    assert a.stop('nope')['code'] == 'not_found'


def test_kill_all_marks_running_cycles(tmp_path):
    vlp = make_vibe_loop(tmp_path)
    a = make_auto(tmp_path, vlp, planner=lambda t: json.dumps(['s1', 's2']))
    r = a.start('цикл')
    assert r['success'] is True
    cid = r['cycle']['cycle_id']
    data = a._load()
    data['cycles'][cid]['status'] = 'running'
    a._save(data)
    k = a.kill_all()
    assert k['success'] is True and k['killed'] == 1
    assert a.get_cycle(cid)['status'] == 'killed'
    assert a.metrics()['global_kill'] is True
    r2 = a.start('новый цикл после kill_all')
    assert r2['success'] is True
    assert a.metrics()['global_kill'] is False


def test_limit_max_tasks(tmp_path):
    vlp = make_vibe_loop(tmp_path)
    a = make_auto(tmp_path, vlp, planner=lambda t: json.dumps(['s1', 's2', 's3']))
    r = a.start('три шага', max_tasks=1)
    assert r['success'] is False and r['code'] == 'limit_reached' and r['reason'] == 'max_tasks'
    cycle = r['cycle']
    assert cycle['status'] == 'limit_reached'
    assert cycle['counters']['tasks_done'] == 1
    assert cycle['plan'][1]['status'] == 'pending'
    assert a.metrics()['counters']['cycles_limit'] == 1
    kinds = {e['kind'] for e in a.journal(limit=50)}
    assert 'vibe.auto.limit' in kinds


def test_limit_max_hours(tmp_path):
    now = [1000.0]
    vlp = make_vibe_loop(tmp_path)
    orig_run = vlp.run

    def run_slow(request, **kw):
        now[0] += 7200.0
        return orig_run(request, **kw)

    vlp.run = run_slow
    a = make_auto(tmp_path, vlp, planner=lambda t: json.dumps(['s1', 's2']), now_fn=lambda: now[0])
    r = a.start('два шага', max_hours=1.0)
    assert r['success'] is False and r['reason'] == 'max_hours'
    assert r['cycle']['counters']['tasks_done'] == 1


def test_tasks_per_hour_limit_and_metric_window(tmp_path):
    vlp = make_vibe_loop(tmp_path)
    a = make_auto(tmp_path, vlp, planner=lambda t: json.dumps(['s1', 's2']))
    r = a.start('цикл A', max_tasks=2, max_tasks_per_hour=100)
    assert r['success'] is True
    assert a.metrics()['auto_loop_tasks_per_hour'] == 2
    r2 = a.start('цикл B', max_tasks=2, max_tasks_per_hour=2)
    assert r2['success'] is False and r2['reason'] == 'max_tasks_per_hour'
    assert r2['cycle']['plan'][0]['status'] == 'pending'
    data = a._load()
    data['task_starts'].append(time.time() - 7200)
    assert a._tasks_per_hour(data) == 2


def test_critical_step_needs_token_and_resume_applies(tmp_path):
    vlp = make_vibe_loop(tmp_path, llm=json.dumps(PATCH_CRIT))
    a = make_auto(tmp_path, vlp, planner=lambda t: json.dumps(['правка main.py']))
    r = a.start('critical', apply=True)
    assert r['success'] is False and r['code'] == 'confirmation_required'
    cycle = r['cycle']
    assert cycle['status'] == 'awaiting_confirmation'
    assert cycle['plan'][0]['status'] == 'awaiting_confirmation'
    assert vlp._test_state['applied'] == []
    run_id = r['run_id']
    assert run_id
    r_no = a.resume(cycle['cycle_id'])
    assert r_no['success'] is False and r_no['code'] == 'confirmation_required'
    assert vlp._test_state['applied'] == []
    conf = vlp.request_confirmation(run_id)
    assert conf['success']
    r_bad = a.resume(cycle['cycle_id'], confirmation_token='forged-token')
    assert r_bad['success'] is False and r_bad['code'] == 'confirmation_invalid'
    assert vlp._test_state['applied'] == []
    r_ok = a.resume(cycle['cycle_id'], confirmation_token=conf['confirmation_id'])
    assert r_ok['success'] is True
    assert r_ok['cycle']['status'] == 'done'
    assert vlp._test_state['applied'] == ['vibe-c']
    assert a.metrics()['counters']['confirmations_required'] == 1
    kinds = {e['kind'] for e in a.journal(limit=50)}
    assert 'vibe.auto.confirmation_required' in kinds and 'vibe.auto.resume' in kinds


def test_kill9_resume_continues_cycle_from_checkpoint(tmp_path):
    vlp = make_vibe_loop(tmp_path)
    calls = {'n': 0}
    orig_run = vlp.run

    def die_on_second(request, **kw):
        calls['n'] += 1
        if calls['n'] == 2:
            raise KeyboardInterrupt('kill -9')
        return orig_run(request, **kw)

    vlp.run = die_on_second
    a = make_auto(tmp_path, vlp, planner=lambda t: json.dumps(['s1', 's2']))
    with pytest.raises(KeyboardInterrupt):
        a.start('два шага')
    cid = a.list_cycles()[0]['cycle_id']
    on_disk = a.get_cycle(cid)
    assert on_disk['status'] == 'running' and on_disk['current'] == 1
    assert on_disk['plan'][0]['status'] == 'done' and on_disk['plan'][1]['status'] == 'running'
    _vibe.reset_cache()
    vlp2 = make_vibe_loop(tmp_path)
    a2 = make_auto(tmp_path, vlp2, planner=lambda t: json.dumps(['s1', 's2']))
    r = a2.resume(cid)
    assert r['success'] is True
    cycle = r['cycle']
    assert cycle['status'] == 'done'
    assert [s['status'] for s in cycle['plan']] == ['done', 'done']
    assert cycle['counters']['tasks_done'] == 2
    kinds = {e['kind'] for e in a2.journal(limit=50, cycle_id=cid)}
    assert 'vibe.auto.resume' in kinds


def test_council_retry_and_abort(tmp_path):
    vlp = make_vibe_loop(tmp_path, preview_ok=False)
    a = make_auto(tmp_path, vlp, planner=lambda t: json.dumps(['s1', 's2']),
                  council_fn=lambda q, ctx: {'verdict': 'попробуй еще раз'})
    r = a.start('два шага', council=True)
    assert r['success'] is False and r['code'] == 'steps_failed'
    cycle = r['cycle']
    assert cycle['plan'][0]['status'] == 'failed'
    assert cycle['plan'][1]['status'] == 'failed'
    assert cycle['counters']['council_calls'] == 2
    kinds = {e['kind'] for e in a.journal(limit=50)}
    assert 'vibe.auto.council' in kinds

    vlp2 = make_vibe_loop(tmp_path, preview_ok=False)
    a2 = make_auto(tmp_path, vlp2, planner=lambda t: json.dumps(['s1', 's2']),
                   council_fn=lambda q, ctx: {'verdict': 'ABORT — опасно'})
    r2 = a2.start('два шага', council=True)
    assert r2['success'] is False and r2['code'] == 'council_abort'
    assert r2['cycle']['plan'][1]['status'] == 'pending'
    assert r2['cycle']['counters']['tasks_failed'] == 1


def test_validation_empty_task_and_bad_mode(tmp_path):
    vlp = make_vibe_loop(tmp_path)
    a = make_auto(tmp_path, vlp)
    assert a.start('')['code'] == 'empty_request'
    assert a.start('x', mode='weird')['code'] == 'bad_mode'
    assert a.resume('nope')['code'] == 'not_found'


# ------------------------------------------------------------- e2e REST

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu vibe auto e2e')
    app.middleware('http')(local_origin_guard)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture()
def client(tmp_path):
    _vibe.reset_cache()
    vlp = make_vibe_loop(tmp_path)
    _loop.set_vibe_loop(vlp)
    _auto.set_auto_loop(make_auto(tmp_path, vlp, planner=lambda t: json.dumps(['шаг один', 'шаг два'])))
    yield TestClient(build_app(), base_url='http://localhost:8080')
    _loop.set_vibe_loop(None)
    _auto.set_auto_loop(None)
    _vibe.reset_cache()


def test_auto_read_only_endpoints(client):
    for path in ('/api/vibe/auto', '/api/vibe/auto/cycles', '/api/vibe/auto/journal', '/api/vibe/auto/metrics'):
        r = client.get(path)
        assert r.status_code == 200 and r.json()['success'] is True, path
    m = client.get('/api/vibe/auto/metrics').json()['metrics']
    assert 'auto_loop_tasks_per_hour' in m and 'limits' in m


def test_auto_mutating_requires_origin(client):
    r = client.post('/api/vibe/auto/start', json={'task': 'x', 'background': False})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    r = client.post('/api/vibe/auto/kill', json={})
    assert r.status_code == 403


def test_auto_start_stop_resume_flow_with_origin(client):
    r = client.post('/api/vibe/auto/start', json={'task': 'два шага', 'background': False}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    cycle = r.json()['cycle']
    assert cycle['status'] == 'done'
    cid = cycle['cycle_id']
    d = client.get('/api/vibe/auto/cycles/' + cid)
    assert d.status_code == 200
    body = d.json()
    assert body['cycle']['cycle_id'] == cid and isinstance(body['journal'], list) and body['checkpoint']
    cycles = client.get('/api/vibe/auto/cycles').json()['cycles']
    assert len(cycles) == 1
    j = client.get('/api/vibe/auto/journal?cycle_id=' + cid).json()['journal']
    assert any(e['kind'] == 'vibe.auto.done' for e in j)
    assert client.get('/api/vibe/auto/cycles/nope').status_code == 404
    s = client.post('/api/vibe/auto/%s/stop' % cid, json={}, headers=GOOD_ORIGIN)
    assert s.status_code == 422 and s.json()['code'] == 'bad_status'
    assert client.post('/api/vibe/auto/nope/stop', json={}, headers=GOOD_ORIGIN).status_code == 404
    k = client.post('/api/vibe/auto/kill', json={}, headers=GOOD_ORIGIN)
    assert k.status_code == 200 and k.json()['success'] is True
    m = client.get('/api/vibe/auto/metrics').json()['metrics']
    assert m['auto_loop_tasks_per_hour'] == 2 and m['counters']['cycles_total'] == 1


def test_auto_resume_bad_status_409(client):
    r = client.post('/api/vibe/auto/start', json={'task': 'x', 'background': False}, headers=GOOD_ORIGIN)
    cid = r.json()['cycle']['cycle_id']
    r2 = client.post('/api/vibe/auto/%s/resume' % cid, json={}, headers=GOOD_ORIGIN)
    assert r2.status_code == 409 and r2.json()['code'] == 'bad_status'
    r3 = client.post('/api/vibe/auto/nope/resume', json={}, headers=GOOD_ORIGIN)
    assert r3.status_code == 404
