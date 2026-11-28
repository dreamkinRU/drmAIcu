# -*- coding: utf-8 -*-
"""Lane4 VIBE (issue #110, R-054): core/vibe/loop.py — vibe-coding loop (skill match → route → генерация →
preview/self-check → heal → apply через PATCHMASTER), checkpoint/resume, CRITICAL confirmation.

Все внешние вызовы (llm/router/skills/gateway/preview/test_apply/apply) — моки.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import obs as _obs  # noqa: E402
from core import vibe as _vibe  # noqa: E402
from core.vibe import loop as _loop  # noqa: E402

PATCH_OK = {'patch_id': 'vibe-t', 'operations': [
    {'target_file': 'tools/notes.txt', 'type': 'full_replace', 'full_file_content': 'hello'}]}
PATCH_CRIT = {'patch_id': 'vibe-c', 'operations': [
    {'target_file': 'main.py', 'type': 'full_replace', 'full_file_content': 'x = 1'}]}

ROUTE = {'model': 'qwen-coder', 'provider': 'ollama', 'reason': 'test route'}


class FakeSkills:
    def list_skills(self):
        return [{'name': 'repo-status', 'valid': True, 'description': 'статус репозитория git',
                 'capabilities': [{'name': 'status', 'target': 'repos.status'}]},
                {'name': 'broken', 'valid': False, 'description': 'x'}]

    def get(self, name):
        return None


def make_loop(tmp_path, llm=None, preview_ok=True, apply_result=None, **kw):
    state = {'llm_calls': [], 'applied': []}

    def _llm(prompt, model=None, provider=None):
        state['llm_calls'].append({'prompt': prompt, 'model': model, 'provider': provider})
        return llm(prompt) if callable(llm) else (llm or json.dumps(PATCH_OK))

    def _apply(patch):
        state['applied'].append(patch.get('patch_id'))
        return apply_result if apply_result is not None else {'success': True, 'report': {'files': ['tools/notes.txt']}}

    loop = _loop.VibeLoop(
        llm=_llm,
        router=kw.pop('router', lambda t: dict(ROUTE)),
        skills=kw.pop('skills', FakeSkills()),
        gateway=kw.pop('gateway', lambda cid, params, token=None: {'success': True, 'status': 'done'}),
        preview=kw.pop('preview', lambda p: {'success': preview_ok, 'operations': p.get('operations', [])} if preview_ok else {'success': False, 'error': 'tsc: type error'}),
        test_apply=kw.pop('test_apply', lambda p: {'success': True, 'message': 'test ok'}),
        apply=_apply,
        base_dir=str(tmp_path),
        **kw,
    )
    loop._test_state = state
    return loop


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    _obs.reset()
    _vibe.reset_cache()
    yield tmp_path
    _vibe.reset_cache()


def test_match_skill_deterministic():
    m = _loop.match_skill('покажи статус репозитория', FakeSkills())
    assert m['name'] == 'repo-status'
    assert _loop.match_skill('zzz qqq', FakeSkills()) is None
    assert _loop.match_skill('что угодно', None) is None


def test_run_happy_path_preview_ready_and_checkpoint(tmp_path):
    lp = make_loop(tmp_path)
    r = lp.run('обнови tools/notes.txt и покажи статус репозитория')
    assert r['success'] is True
    run = r['run']
    assert run['status'] == 'preview_ready'
    assert run['skill']['name'] == 'repo-status'
    assert run['route'] == ROUTE
    assert run['patch']['patch_id'] == 'vibe-t'
    assert len(run['attempts']) == 1 and run['attempts'][0]['ok']
    assert lp._test_state['applied'] == []
    # checkpoint на диске: envelope + run
    data, err = _vibe.load_state(base_dir=str(tmp_path))
    assert err is None and run['run_id'] in data['runs']
    assert data['counters']['runs_total'] == 1
    assert data['counters']['first_iteration_success'] == 1
    m = lp.metrics()
    assert m['vibe_first_iteration_success_rate'] == 1.0
    # journal
    kinds = {e['kind'] for e in _vibe.journal_read(base_dir=str(tmp_path))}
    assert 'vibe.run' in kinds and 'vibe.step' in kinds
    # prompt содержит skill-инструкцию только релевантного skill (ленивая подгрузка)
    assert 'repo-status' in lp._test_state['llm_calls'][0]['prompt']


def test_run_apply_non_critical(tmp_path):
    lp = make_loop(tmp_path)
    r = lp.run('измени tools/notes.txt', apply=True)
    assert r['success'] is True
    assert r['run']['status'] == 'applied'
    assert lp._test_state['applied'] == ['vibe-t']
    assert lp.get_run(r['run']['run_id'])['status'] == 'applied'


def test_run_apply_critical_requires_confirmation_token(tmp_path):
    lp = make_loop(tmp_path, llm=json.dumps(PATCH_CRIT))
    r = lp.run('измени main.py', apply=True)
    assert r['success'] is False and r['code'] == 'confirmation_required'
    assert r['run']['status'] == 'preview_ready'
    assert r['run']['confirmation_required'] is True
    assert lp._test_state['applied'] == []
    conf = lp.request_confirmation(r['run']['run_id'])
    assert conf['success'] and conf['confirmation_id']
    r2 = lp.apply_run(r['run']['run_id'], confirmation_token=conf['confirmation_id'])
    assert r2['success'] is True and r2['run']['status'] == 'applied'
    assert lp._test_state['applied'] == ['vibe-c']


def test_confirmation_token_single_use_and_bound_to_params(tmp_path):
    lp = make_loop(tmp_path, llm=json.dumps(PATCH_CRIT))
    r1 = lp.run('измени main.py')
    r2 = lp.run('ещё раз main.py')
    conf = lp.request_confirmation(r1['run']['run_id'])
    # чужой run с чужим token → params-hash mismatch
    bad = lp.apply_run(r2['run']['run_id'], confirmation_token=conf['confirmation_id'])
    assert bad['success'] is False and bad['code'] == 'confirmation_invalid'
    # replay после успешного apply: token уже consumed
    ok = lp.apply_run(r1['run']['run_id'], confirmation_token=conf['confirmation_id'])
    assert ok['success'] is True


def test_healing_retry_then_success(tmp_path):
    answers = iter(['не json вообще', json.dumps(PATCH_OK)])
    lp = make_loop(tmp_path, llm=lambda p: next(answers))
    r = lp.run('сделай tools/notes.txt', max_iterations=3)
    assert r['success'] is True
    assert len(r['run']['attempts']) == 2
    assert r['run']['attempts'][0]['signal'] == 'tool_call_invalid'
    data, _ = _vibe.load_state(base_dir=str(tmp_path))
    assert data['counters']['heal_retries'] == 1
    assert data['counters']['first_iteration_success'] == 0
    assert lp.metrics()['vibe_first_iteration_success_rate'] == 0.0


def test_escalation_after_max_iterations(tmp_path):
    lp = make_loop(tmp_path, preview_ok=False)
    r = lp.run('сломай всё', max_iterations=2)
    assert r['success'] is False and r['escalated'] is True
    assert r['run']['status'] == 'escalated'
    assert len(r['run']['attempts']) == 2
    data, _ = _vibe.load_state(base_dir=str(tmp_path))
    assert data['counters']['escalations'] == 1
    ev = _obs.query(kind='vibe.escalate')
    assert ev


def test_resume_after_interrupt(tmp_path):
    # первый запуск: 1 attempt и фейл (max_iterations=1) → failed
    lp = make_loop(tmp_path, llm='no json', max_iterations=1)
    r = lp.run('задача', max_iterations=1)
    assert r['run']['status'] in ('failed', 'escalated')
    rid = r['run']['run_id']
    # "kill -9": новый loop поверх того же state — run читается с диска
    lp2 = make_loop(tmp_path, llm=json.dumps(PATCH_OK))
    assert lp2.get_run(rid)['status'] in ('failed', 'escalated')
    r2 = lp2.resume(rid)
    assert r2['success'] is True
    assert r2['run']['status'] == 'preview_ready'
    assert len(r2['run']['attempts']) == 2


def test_cancel(tmp_path):
    lp = make_loop(tmp_path)
    r = lp.run('задача')
    rid = r['run']['run_id']
    c = lp.cancel(rid)
    assert c['success'] is True and c['run']['status'] == 'cancelled'
    assert lp.cancel(rid)['code'] == 'bad_status'
    assert lp.cancel('nope')['code'] == 'not_found'


def test_feedback_thumbs_down_triggers_heal(tmp_path):
    lp = make_loop(tmp_path)
    r = lp.run('задача')
    rid = r['run']['run_id']
    # подменяем llm у того же loop, чтобы heal пошёл с фейлом
    lp._llm = lambda prompt, model=None, provider=None: 'нет валидного json'
    f = lp.feedback(rid, 'thumbs_down', note='не то')
    assert f['success'] is False
    assert f['run']['status'] in ('failed', 'escalated')
    kinds = {e['kind'] for e in _vibe.journal_read(base_dir=str(tmp_path))}
    assert 'vibe.feedback' in kinds
    assert lp.feedback(rid, 'bad')['code'] == 'bad_verdict'


def test_orchestrated_mode_uses_orchestrator(tmp_path):
    class FakeOrch:
        def run(self, request, base_route=None):
            return {'success': True, 'patch': {'patch_id': 'vibe-orch', 'operations': PATCH_OK['operations']},
                    'subtasks': [{'ok': True, 'winner': {'model': 'm2'}}]}

    lp = make_loop(tmp_path, orchestrator=FakeOrch())
    r = lp.run('длинная задача: заметка и статус репо', mode='orchestrated')
    assert r['success'] is True
    assert r['run']['status'] == 'preview_ready'
    assert r['run']['patch']['patch_id'] == 'vibe-orch'
    assert r['run']['orchestration']


def test_validation_empty_request_and_bad_mode(tmp_path):
    lp = make_loop(tmp_path)
    assert lp.run('')['code'] == 'empty_request'
    assert lp.run('x', mode='weird')['code'] == 'bad_mode'


def test_exec_action_via_gateway(tmp_path):
    gw = []
    lp = make_loop(tmp_path, gateway=lambda cid, params, token=None: gw.append((cid, params, token)) or {'success': True})
    r = lp.exec_action('repos.status', {'path': '.'}, confirmation_token='tok')
    assert r['success'] is True
    assert gw == [('repos.status', {'path': '.'}, 'tok')]


def test_list_runs_and_status(tmp_path):
    lp = make_loop(tmp_path)
    lp.run('первая')
    lp.run('вторая')
    runs = lp.list_runs()
    assert len(runs) == 2
    st = lp.status()
    assert st['runs_total'] == 2 and st['active'] == []
    assert set(st['modes']) == {'single', 'orchestrated'}
