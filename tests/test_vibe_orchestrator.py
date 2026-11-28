# -*- coding: utf-8 -*-
"""Lane4 VIBE (issue #110, R-055): core/vibe/orchestrator.py — multi-model orchestration (генерация → self-check → judge).

Все внешние вызовы (llm/router/judge/self_check) — моки.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.vibe.orchestrator import Orchestrator, extract_patch_json  # noqa: E402


def _patch(pid, target='tools/notes.txt'):
    return {'patch_id': pid, 'operations': [{'target_file': target, 'type': 'full_replace',
                                             'full_file_content': 'x=1 # ' + pid}]}


def test_extract_patch_json_plain_and_fenced():
    assert extract_patch_json(json.dumps(_patch('a')))['patch_id'] == 'a'
    fenced = '```json\n' + json.dumps(_patch('b')) + '\n```'
    assert extract_patch_json(fenced)['patch_id'] == 'b'
    assert extract_patch_json('no json here') is None
    assert extract_patch_json(json.dumps({'operations': []})) is None
    assert extract_patch_json(json.dumps({'operations': [{'no_target': 1}]})) is None


def test_plan_split_and_cap():
    o = Orchestrator(llm=lambda *a, **k: '', router=lambda t: {'model': 'm', 'provider': 'p', 'reason': 'r'})
    assert o.plan('одна задача') == ['одна задача']
    many = '. '.join('часть %d' % i for i in range(10))
    parts = o.plan(many)
    assert 1 < len(parts) <= 4
    assert o.plan('') == []


def test_run_multi_model_judge_picks_winner_and_merges():
    prompts = []

    def llm(prompt, model=None, provider=None):
        prompts.append(model)
        return json.dumps(_patch('patch-%s' % model, target='tools/notes-%s.txt' % model))

    def router(task):
        return {'model': 'm1', 'provider': 'ollama', 'reason': 'base'}

    def alternates(task, base):
        return [base, {'model': 'm2', 'provider': 'groq', 'reason': 'alt'}]

    o = Orchestrator(llm=llm, router=router, judge=lambda p: '#2',
                     self_check=lambda p: True, alternates=alternates)
    r = o.run('сделай заметку')
    assert r['success'] is True
    assert sorted(prompts) == ['m1', 'm2']
    assert r['patch']['operations'][0]['target_file'] == 'tools/notes-m2.txt'
    assert r['subtasks'][0]['winner'] == {'model': 'm2', 'provider': 'groq'}


def test_run_judge_fallback_to_first_ok_when_unparseable():
    def llm(prompt, model=None, provider=None):
        return json.dumps(_patch('p-%s' % model))

    o = Orchestrator(llm=llm, router=lambda t: {'model': 'm1', 'provider': 'p', 'reason': 'r'},
                     judge=lambda p: 'не знаю', self_check=lambda p: True,
                     alternates=lambda t, b: [b, {'model': 'm2', 'provider': 'q', 'reason': 'alt'}])
    r = o.run('задача')
    assert r['success'] and r['patch']['operations'][0]['full_file_content'].endswith('p-m1')


def test_run_no_candidate_passes_self_check():
    o = Orchestrator(llm=lambda p, model=None, provider=None: json.dumps(_patch('x')),
                     router=lambda t: {'model': 'm1', 'provider': 'p', 'reason': 'r'},
                     self_check=lambda p: False)
    r = o.run('задача')
    assert r['success'] is False and r['code'] == 'no_winner'
    assert r['subtasks'][0]['ok'] is False


def test_run_llm_failure_counts_as_failed_variant():
    def llm(prompt, model=None, provider=None):
        if model == 'm1':
            raise RuntimeError('ollama down')
        return json.dumps(_patch('p-m2'))

    o = Orchestrator(llm=llm, router=lambda t: {'model': 'm1', 'provider': 'ollama', 'reason': 'r'},
                     judge=lambda p: '#1', self_check=lambda p: True,
                     alternates=lambda t, b: [b, {'model': 'm2', 'provider': 'groq', 'reason': 'alt'}])
    r = o.run('задача')
    assert r['success'] is True
    assert r['patch']['operations'][0]['full_file_content'].endswith('p-m2')
    assert r['subtasks'][0]['variants'][0]['ok'] is False


def test_candidates_cap_and_dedupe():
    base = {'model': 'm1', 'provider': 'p', 'reason': 'r'}
    alts = [base, base, {'model': 'm2', 'provider': 'p2', 'reason': 'a'},
            {'model': 'm3', 'provider': 'p3', 'reason': 'a'}, {'model': 'm4', 'provider': 'p4', 'reason': 'a'}]
    o = Orchestrator(llm=lambda *a, **k: '', router=lambda t: base, alternates=lambda t, b: alts, max_models=3)
    c = o.candidates('t')
    assert len(c) == 3 and c[0] == base
