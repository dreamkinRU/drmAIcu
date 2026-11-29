# -*- coding: utf-8 -*-
"""core.agents — Lane6 COUNCIL (Phase D, issue #117): R-057 (AGENT-01) + R-059 (AGENT-03).

- R-059 `events.py`: EventBus — перечисленные события `plan.created, step.started, tool.call,
  tool.result, file.diff, screen.snapshot, router.switch, quota.warning, confirm.request, error, done`
  (+ council-* расширение), `emit(event, payload)`, подписки, запись в `data/agents/events.jsonl`
  (append-only JSONL, redaction SEC-02, cap по размеру), ring buffer с retention, эмит в `core/obs`
  (read-only). Live trace в UI и JSONL.
- R-057 `council.py`: `run_council(task, agents, judge_model=None) -> {verdict, votes, provenance}` —
  расширение AI-03 (R-020): несколько агентов спорят/голосуют; council-раунды на small локальной
  модели через `core/router` (read-only lookup), финальный вердикт judge — на large.
  `stream_council(...)` — async generator событий для SSE. Provenance: кто предложил, какой вердикт.
- R-057 `provenance.py`: sha256 промптов/вердикта, agent-ref, vote/provenance builders.

Local-first: дефолт — локальные модели; cloud judge — только как fallback по ADR-12 (quota 429).
Модуль stdlib-only на уровне import (lazy-import core/router, core/obs, api.shared).

Persistence: runtime `data/agents/events.jsonl` — в .gitignore, в git только `data/agents/README.md`.
"""
import os

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
AGENTS_DIR = os.path.join(BASE, 'data', 'agents')
EVENTS_PATH = os.path.join(AGENTS_DIR, 'events.jsonl')

from .events import (ALL_EVENT_TYPES, COUNCIL_EVENT_TYPES, EVENT_TYPES, MAX_EVENTS,
                     EventBus, emit, get_bus, journal_read, query, reset_bus, set_bus,
                     subscribe)
from .provenance import (COUNCIL_CRITERIA, agent_ref, build_provenance, prompt_sha256,
                         verdict_sha256, vote_record)
from .council import (DEFAULT_JUDGE, DEFAULT_ROUNDS, FALLBACK_ROUND_MODEL, run_council,
                      stream_council)

__all__ = [
    'BASE', 'AGENTS_DIR', 'EVENTS_PATH',
    'EVENT_TYPES', 'COUNCIL_EVENT_TYPES', 'ALL_EVENT_TYPES', 'MAX_EVENTS',
    'EventBus', 'get_bus', 'set_bus', 'reset_bus', 'emit', 'query', 'journal_read', 'subscribe',
    'COUNCIL_CRITERIA', 'prompt_sha256', 'verdict_sha256', 'agent_ref', 'vote_record',
    'build_provenance',
    'DEFAULT_ROUNDS', 'DEFAULT_JUDGE', 'FALLBACK_ROUND_MODEL', 'run_council', 'stream_council',
]
