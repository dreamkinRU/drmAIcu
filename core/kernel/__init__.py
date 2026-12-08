# -*- coding: utf-8 -*-
"""5.0.0 kernel: event-driven core modules (Stage 3).

Пока только новые модули; agent_engine подключается через фасад без смены поведения.
"""
from .run_context import RunContext, CancellationToken
from .stream_queue import BoundedStreamQueue
from .history import build_run_entry
from .providers import build_candidates, build_judge_model, aresolve_target

__all__ = ['RunContext', 'CancellationToken', 'BoundedStreamQueue', 'build_run_entry',
           'build_candidates', 'build_judge_model', 'aresolve_target']
