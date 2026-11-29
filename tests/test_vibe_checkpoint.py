# -*- coding: utf-8 -*-
"""Lane7 LOOPS (Phase D, issue #118): R-058 AGENT-02 — core/vibe/checkpoint.py + loop.resume из checkpoint.

Приёмка: тест «kill -9 → resume» (эмуляция падения: save checkpoint → новый «процесс» (reset_cache + новый
VibeLoop, state.json при необходимости удалён) → resume), checkpoint после каждого шага, atomic write
(fsync, tmp не остаётся, старый файл цел при сбое), STORAGE_CONTRACT envelope (owner + schema_version,
fail closed на unknown schema_version, no downgrade), path traversal в run_id отклонён.
Все внешние вызовы — моки, без реальных LLM.
"""
import json
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core import obs as _obs  # noqa: E402
from core import vibe as _vibe  # noqa: E402
from core.vibe import checkpoint as _ckpt  # noqa: E402
from core.vibe import loop as _loop  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

PATCH_OK = {'patch_id': 'vibe-ckpt', 'operations': [
    {'target_file': 'tools/notes.txt', 'type': 'full_replace', 'full_file_content': 'hello'}]}
PATCH_CRIT = {'patch_id': 'vibe-ckpt-crit', 'operations': [
    {'target_file': 'main.py', 'type': 'full_replace', 'full_file_content': 'x = 1'}]}

ROUTE = {'model': 'qwen-coder', 'provider': 'ollama', 'reason': 'test route'}


class FakeSkills:
    def list_skills(self):
        return [{'name': 'repo-status', 'valid': True, 'description': 'статус репозитория git',
                 'capabilities': [{'name': 'status', 'target': 'repos.status'}]}]

    def get(self, name):
        return None


def make_loop(tmp_path, llm=None, **kw):
    state = {'llm_calls': [], 'applied': []}

    def _llm(prompt, model=None, provider=None):
        state['llm_calls'].append(prompt)
        return llm(prompt) if callable(llm) else (llm or json.dumps(PATCH_OK))

    def _apply(patch):
        state['applied'].append(patch.get('patch_id'))
        return {'success': True, 'report': {'files': ['tools/notes.txt']}}

    loop = _loop.VibeLoop(
        llm=_llm,
        router=kw.pop('router', lambda t: dict(ROUTE)),
        skills=kw.pop('skills', FakeSkills()),
        gateway=kw.pop('gateway', lambda cid, params, token=None: {'success': True}),
        preview=kw.pop('preview', lambda p: {'success': True, 'operations': p.get('operations', [])}),
        test_apply=kw.pop('test_apply', lambda p: {'success': True}),
        apply=_apply,
        base_dir=str(tmp_path),
        **kw,
    )
    loop._test_state = state
    return loop


@pytest.fixture(autouse=True)
def _clean(tmp_path):
    _obs.reset()
    _vibe.reset_cache()
    yield tmp_path
    _vibe.reset_cache()


def _ckpt_path(base, run_id):
    return os.path.join(str(base), 'checkpoints', run_id + '.json')


# ---------------------------------------------------------------- checkpoint.py contract

def test_save_load_roundtrip_envelope(tmp_path):
    err = _ckpt.save_checkpoint('r1', 'generate', {'run': {'run_id': 'r1', 'status': 'running'}},
                                base_dir=str(tmp_path))
    assert err is None
    path = _ckpt_path(tmp_path, 'r1')
    assert os.path.isfile(path)
    raw = json.loads(_read(path))
    assert raw['owner'] == 'core/vibe'
    assert raw['schema_version'] == 1
    assert raw['data']['run_id'] == 'r1'
    cp = _ckpt.load_checkpoint('r1', base_dir=str(tmp_path))
    assert cp['run_id'] == 'r1' and cp['step'] == 'generate' and cp['saved_at']
    assert cp['state']['run']['status'] == 'running'


def _read(path):
    import io
    return io.open(path, encoding='utf-8').read()


def test_load_missing_returns_none(tmp_path):
    assert _ckpt.load_checkpoint('nope', base_dir=str(tmp_path)) is None
    assert _ckpt.list_checkpoints(base_dir=str(tmp_path)) == []


def test_unknown_schema_fail_closed_and_no_downgrade(tmp_path):
    path = _ckpt_path(tmp_path, 'r1')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'owner': 'core/vibe', 'schema_version': 99, 'data': {'run_id': 'r1', 'step': 'x'}}, f)
    with pytest.raises(RuntimeError, match='UNKNOWN_SCHEMA'):
        _ckpt.load_checkpoint('r1', base_dir=str(tmp_path))
    # write guard: перезапись файла с unknown schema запрещена (no downgrade)
    err = _ckpt.save_checkpoint('r1', 'generate', {'run': {}}, base_dir=str(tmp_path))
    assert err and 'schema_version' in err and 'fail closed' in err
    with open(path, encoding='utf-8') as f:
        assert json.load(f)['schema_version'] == 99
    # list_checkpoints: fail closed — error-маркер, без data
    lst = _ckpt.list_checkpoints(base_dir=str(tmp_path))
    assert lst == [{'run_id': 'r1', 'error': 'UNKNOWN_SCHEMA'}]


def test_corrupt_fail_closed(tmp_path):
    path = _ckpt_path(tmp_path, 'r1')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write('{not json')
    with pytest.raises(RuntimeError, match='CORRUPT'):
        _ckpt.load_checkpoint('r1', base_dir=str(tmp_path))
    assert _ckpt.list_checkpoints(base_dir=str(tmp_path))[0]['error'] == 'CORRUPT'


def test_run_id_mismatch_fail_closed(tmp_path):
    path = _ckpt_path(tmp_path, 'r1')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _ckpt.save_checkpoint('r1', 'generate', {'run': {}}, base_dir=str(tmp_path))
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'owner': 'core/vibe', 'schema_version': 1,
                   'data': {'run_id': 'OTHER', 'step': 'x', 'state': {}}}, f)
    with pytest.raises(RuntimeError, match='CORRUPT'):
        _ckpt.load_checkpoint('r1', base_dir=str(tmp_path))


def test_bad_run_id_rejected_path_traversal(tmp_path):
    for bad in ('../evil', '..', '.', 'a/b', 'a\\b', '', 'x' * 200, 'r\n1'):
        with pytest.raises(ValueError):
            _ckpt.save_checkpoint(bad, 's', {}, base_dir=str(tmp_path))
        with pytest.raises(ValueError):
            _ckpt.load_checkpoint(bad, base_dir=str(tmp_path))
    assert not os.path.exists(os.path.join(str(tmp_path), 'evil.json'))
    assert not os.path.exists(os.path.join(str(tmp_path), 'checkpoints', '..json'))


def test_atomic_write_fsync_failure_keeps_previous_and_no_tmp(tmp_path, monkeypatch):
    assert _ckpt.save_checkpoint('r1', 'step1', {'v': 1}, base_dir=str(tmp_path)) is None
    real_fsync = os.fsync

    def boom(fd):
        raise OSError('fsync boom')

    monkeypatch.setattr(os, 'fsync', boom)
    with pytest.raises(OSError):
        _ckpt.save_checkpoint('r1', 'step2', {'v': 2}, base_dir=str(tmp_path))
    monkeypatch.setattr(os, 'fsync', real_fsync)
    # старый checkpoint цел, tmp-файлов не осталось
    cp = _ckpt.load_checkpoint('r1', base_dir=str(tmp_path))
    assert cp['step'] == 'step1' and cp['state'] == {'v': 1}
    d = os.path.join(str(tmp_path), 'checkpoints')
    assert sorted(os.listdir(d)) == ['r1.json']


def test_list_checkpoints_sorted_and_multiple(tmp_path):
    _ckpt.save_checkpoint('r1', 'generate', {'n': 1}, base_dir=str(tmp_path))
    _ckpt.save_checkpoint('r2', 'preview', {'n': 2}, base_dir=str(tmp_path))
    lst = _ckpt.list_checkpoints(base_dir=str(tmp_path))
    assert {c['run_id'] for c in lst} == {'r1', 'r2'}
    assert all(c.get('step') for c in lst)


# ---------------------------------------------------------------- loop: checkpoint после каждого шага

def test_loop_writes_checkpoint_on_every_step(tmp_path):
    lp = make_loop(tmp_path)
    r = lp.run('обнови tools/notes.txt и покажи статус репозитория')
    assert r['success'] is True
    rid = r['run']['run_id']
    cp = _ckpt.load_checkpoint(rid, base_dir=str(tmp_path))
    assert cp is not None
    assert cp['step'] == 'done'
    assert cp['state']['run']['run_id'] == rid
    assert cp['state']['run']['status'] == 'preview_ready'
    assert len(cp['state']['run']['attempts']) == 1
    # checkpoint есть в list_checkpoints и в status()
    assert any(c['run_id'] == rid for c in _ckpt.list_checkpoints(base_dir=str(tmp_path)))
    assert lp.status()['checkpoints'] >= 1
    assert lp.get_checkpoint(rid)['run_id'] == rid
    # journal: vibe.step по шагам + vibe.run
    kinds = {e['kind'] for e in _vibe.journal_read(base_dir=str(tmp_path))}
    assert {'vibe.run', 'vibe.step'} <= kinds


def test_loop_checkpoint_redacts_secrets(tmp_path):
    secret_patch = {'patch_id': 'vibe-sec', 'operations': [
        {'target_file': 'tools/notes.txt', 'type': 'full_replace',
         'full_file_content': 'password: hunter2'}]}
    lp = make_loop(tmp_path, llm=json.dumps(secret_patch))
    r = lp.run('задача')
    rid = r['run']['run_id']
    raw = _read(_ckpt_path(tmp_path, rid))
    assert 'hunter2' not in raw
    assert '***' in raw


# ---------------------------------------------------------------- kill -9 → resume (эмуляция падения)

def test_kill9_resume_new_process_from_checkpoint(tmp_path):
    # «процесс 1»: run падает после 1 attempt (max_iterations=1)
    lp = make_loop(tmp_path, llm='no json at all')
    r = lp.run('сложная задача', max_iterations=1)
    rid = r['run']['run_id']
    assert r['run']['status'] in ('failed', 'escalated')
    # checkpoint на диске после каждого шага — последняя контрольная точка с 1 attempt
    cp = _ckpt.load_checkpoint(rid, base_dir=str(tmp_path))
    assert cp is not None and len(cp['state']['run']['attempts']) == 1
    # kill -9: in-memory cache убит, «новый процесс» — новый VibeLoop поверх того же диска
    _vibe.reset_cache()
    lp2 = make_loop(tmp_path, llm=json.dumps(PATCH_OK))
    assert lp2.get_run(rid)['status'] in ('failed', 'escalated')
    r2 = lp2.resume(rid)
    assert r2['success'] is True
    assert r2['run']['status'] == 'preview_ready'
    assert len(r2['run']['attempts']) == 2  # продолжение с последней контрольной точки, не с начала
    cp2 = _ckpt.load_checkpoint(rid, base_dir=str(tmp_path))
    assert cp2['step'] == 'done' and len(cp2['state']['run']['attempts']) == 2
    j = _vibe.journal_read(run_id=rid, base_dir=str(tmp_path))
    assert any(e['kind'] == 'vibe.resume' and e.get('from_step') for e in j)


def test_kill9_resume_restores_run_from_checkpoint_when_state_lost(tmp_path):
    # «процесс 1»: run падает; checkpoint на диске
    lp = make_loop(tmp_path, llm='no json at all')
    r = lp.run('сложная задача', max_iterations=1)
    rid = r['run']['run_id']
    assert r['run']['status'] in ('failed', 'escalated')
    # kill -9 + state.json потерян (например, eviction/удаление): новый процесс видит только checkpoint
    os.remove(_vibe._paths(str(tmp_path))['state'])
    _vibe.reset_cache()
    lp2 = make_loop(tmp_path, llm=json.dumps(PATCH_OK))
    assert lp2.get_run(rid) is None  # state.json пуст — run «потерян» без checkpoint
    r2 = lp2.resume(rid)
    assert r2['success'] is True
    assert r2['run']['status'] == 'preview_ready'
    assert len(r2['run']['attempts']) == 2  # восстановлено из checkpoint: attempts не потеряны
    data, err = _vibe.load_state(base_dir=str(tmp_path))
    assert err is None and rid in data['runs']  # run восстановлен обратно в state.json
    j = [e for e in _vibe.journal_read(run_id=rid, base_dir=str(tmp_path)) if e['kind'] == 'vibe.resume']
    assert j and j[-1].get('restored_from_checkpoint') is True


def test_resume_unknown_schema_checkpoint_fail_closed(tmp_path):
    lp = make_loop(tmp_path, llm='no json at all')
    r = lp.run('задача', max_iterations=1)
    rid = r['run']['run_id']
    path = _ckpt_path(tmp_path, rid)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'owner': 'core/vibe', 'schema_version': 99, 'data': {'run_id': rid, 'step': 'x', 'state': {}}}, f)
    _vibe.reset_cache()
    lp2 = make_loop(tmp_path, llm=json.dumps(PATCH_OK))
    r2 = lp2.resume(rid)
    assert r2['success'] is False and r2['code'] == 'checkpoint_unreadable'
    assert 'UNKNOWN_SCHEMA' in r2['error']
    # run не тронут (fail closed — не продолжаем «с начала» молча)
    assert lp2.get_run(rid)['status'] in ('failed', 'escalated')


def test_resume_not_found_and_bad_status(tmp_path):
    lp = make_loop(tmp_path)
    assert lp.resume('nope')['code'] == 'not_found'
    r = lp.run('задача')
    rid = r['run']['run_id']
    assert lp.resume(rid)['code'] == 'bad_status'  # preview_ready — не resume


def test_resume_critical_apply_requires_fresh_token(tmp_path):
    # run с apply_requested падает на 1-й attempt; на resume генерируется CRITICAL patch
    lp = make_loop(tmp_path, llm='no json at all')
    r = lp.run('измени main.py', apply=True, max_iterations=1)
    rid = r['run']['run_id']
    assert r['run']['status'] in ('failed', 'escalated')
    assert lp._test_state['applied'] == []
    lp._llm = lambda prompt, model=None, provider=None: json.dumps(PATCH_CRIT)
    # resume без token: patch CRITICAL → apply отклонён, нужен свежий single-use token
    r2 = lp.resume(rid)
    assert r2['success'] is False and r2['code'] == 'confirmation_required'
    assert lp._test_state['applied'] == []
    # после r2 run в preview_ready → повторный resume отклонён; token проверяем через apply_run
    assert lp.resume(rid)['code'] == 'bad_status'
    bad = lp.apply_run(rid, confirmation_token='not-a-real-token')
    assert bad['success'] is False and bad['code'] == 'confirmation_invalid'
    # свежий token → apply проходит (семантика Capability Gateway сохранена)
    conf = lp.request_confirmation(rid)
    assert conf['success'] and conf['confirmation_id']
    ok = lp.apply_run(rid, confirmation_token=conf['confirmation_id'])
    assert ok['success'] is True and ok['run']['status'] == 'applied'
    assert lp._test_state['applied'] == ['vibe-ckpt-crit']


# ---------------------------------------------------------------- e2e REST (slim, без nicegui)

class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu vibe checkpoint e2e')
    app.middleware('http')(local_origin_guard)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture()
def client(tmp_path):
    _vibe.reset_cache()
    lp = make_loop(tmp_path, llm='no json at all')
    _loop.set_vibe_loop(lp)
    yield TestClient(build_app(), base_url='http://localhost:8080'), tmp_path, lp
    _loop.set_vibe_loop(None)
    _vibe.reset_cache()


def test_api_checkpoints_and_resume_e2e(client):
    cl, tmp_path, lp = client
    # read-only endpoints
    r = cl.get('/api/vibe/checkpoints')
    assert r.status_code == 200 and r.json()['success'] is True and r.json()['checkpoints'] == []
    st = cl.get('/api/vibe/status').json()['status']
    assert st['checkpoints'] == 0
    # run падает (max_iterations=1) → checkpoint на диске
    r = cl.post('/api/vibe/run', json={'request': 'задача', 'max_iterations': 1}, headers=GOOD_ORIGIN)
    rid = r.json()['run']['run_id']
    assert r.json()['run']['status'] in ('failed', 'escalated')
    cps = cl.get('/api/vibe/checkpoints').json()['checkpoints']
    assert any(c['run_id'] == rid for c in cps)
    d = cl.get('/api/vibe/runs/' + rid).json()
    assert d['checkpoint']['run_id'] == rid and d['checkpoint']['step']
    # resume без Origin → 403 (origin-guard); с Origin → 200
    assert cl.post('/api/vibe/runs/%s/resume' % rid, json={}).status_code == 403
    lp._llm = lambda prompt, model=None, provider=None: json.dumps(PATCH_OK)
    r2 = cl.post('/api/vibe/runs/%s/resume' % rid, json={}, headers=GOOD_ORIGIN)
    assert r2.status_code == 200 and r2.json()['success'] is True
    assert r2.json()['run']['status'] == 'preview_ready'
    assert len(r2.json()['run']['attempts']) == 2
    # checkpoint обновлён после resume
    cp = cl.get('/api/vibe/runs/' + rid).json()['checkpoint']
    assert cp['step'] == 'done'
