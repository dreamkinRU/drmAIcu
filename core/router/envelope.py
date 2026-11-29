"""lane34 R-096: единый SSE-envelope (sse-v1) для всех stream-ответов роутера/движка.

Формат: `data: {"envelope":"sse-v1","type":...,\"ts\":...}\n\n`. Read-only модуль, stdlib-only.
"""
import json
import time

ENVELOPE = 'sse-v1'


def event(event_type, **fields):
    """dict события envelope sse-v1."""
    return {'envelope': ENVELOPE, 'type': str(event_type), 'ts': time.time(), **fields}


def sse_line(event_type, **fields):
    """Строка SSE: `data: <json>\\n\\n`."""
    return 'data: ' + json.dumps(event(event_type, **fields), ensure_ascii=False) + '\n\n'


def decision_event(decision, task=None):
    """router.decision событие из matrix.route()/lookup()."""
    return event('router.decision', decision=decision, task=task or {'kind': 'chat'})
