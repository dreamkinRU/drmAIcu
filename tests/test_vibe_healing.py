# -*- coding: utf-8 -*-
"""Lane4 VIBE (issue #110, R-056): core/vibe/healing.py — self-healing auto-retry/escalation.

Все внешние вызовы — через инъектированный step (моки): сигналы self_check_failed /
tool_call_invalid_x2 / user_thumbs_down, escalation после N подряд без пользователя.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.vibe.healing import Healer, heal, parse_judge_winner  # noqa: E402

ROUTE = {'model': 'm1', 'provider': 'ollama', 'reason': 'test'}


def test_heal_success_first_attempt():
    calls = []

    def step(variant):
        calls.append(variant['attempt'])
        return {'ok': True, 'result': {'patch': 1}}

    r = heal(step, ROUTE, Healer(max_retries=3))
    assert r['ok'] and r['attempts'] == 1 and r['escalated'] is False
    assert calls == [1]


def test_heal_retries_then_success_and_uses_alternate_model():
    seen = []

    def step(variant):
        seen.append((variant['attempt'], variant['model'], variant['prompt_suffix']))
        if variant['attempt'] < 2:
            return {'ok': False, 'signal': 'self_check_failed', 'feedback': 'tsc error line 3'}
        return {'ok': True, 'result': 'ok'}

    h = Healer(max_retries=3, alternate_models=[{'model': 'm2', 'provider': 'groq'}])
    r = heal(step, ROUTE, h)
    assert r['ok'] and r['attempts'] == 2 and r['escalated'] is False
    assert seen[0][1] == 'm1'
    assert seen[1][1] == 'm2'
    assert 'tsc error line 3' in seen[1][2]


def test_heal_escalates_after_max_retries_without_user():
    def step(variant):
        return {'ok': False, 'signal': 'self_check_failed', 'feedback': 'boom %d' % variant['attempt']}

    r = heal(step, ROUTE, Healer(max_retries=3), max_retries=3)
    assert r['ok'] is False and r['escalated'] is True and r['attempts'] == 3
    assert r['signals'] == ['self_check_failed'] * 3


def test_tool_call_invalid_x2_signal():
    h = Healer(max_retries=5)
    assert h.record_failure('tool_call_invalid') == 'tool_call_invalid'
    assert h.record_failure('tool_call_invalid') == 'tool_call_invalid_x2'
    assert h.record_failure('user_thumbs_down') == 'user_thumbs_down'
    assert h.should_escalate() is False
    h2 = Healer(max_retries=2)
    h2.record_failure('self_check_failed')
    assert h2.should_escalate() is False
    h2.record_failure('self_check_failed')
    assert h2.should_escalate() is True


def test_heal_exception_in_step_counts_as_failure():
    def step(variant):
        raise RuntimeError('llm down')

    r = heal(step, ROUTE, Healer(max_retries=2), max_retries=2)
    assert r['ok'] is False and r['escalated'] is True
    assert 'exception' in (r.get('result') or '') or r['last_signal'] == 'self_check_failed'


def test_parse_judge_winner():
    assert parse_judge_winner('лучший #2', 3) == 1
    assert parse_judge_winner('Вариант 3', 3) == 2
    assert parse_judge_winner('#9', 3) is None
    assert parse_judge_winner('ничего', 3) is None
