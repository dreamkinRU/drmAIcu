# -*- coding: utf-8 -*-
"""5.0.0 Stage 3: RunContext — единый контекст выполнения задачи.

task_id/trace_id/deadline/cancellation token. Сейчас — новый модуль рядом со
старым кодом (feature-flag cutover), agent_engine будет использовать его на
следующих этапах.
"""
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Optional


class CancellationToken:
    """Потокобезопасный токен отмены."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def throw_if_cancelled(self) -> None:
        if self.cancelled:
            raise CancelledError('run cancelled')


class CancelledError(Exception):
    pass


@dataclass
class RunContext:
    task_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    trace_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    deadline: Optional[float] = None
    cancellation: CancellationToken = field(default_factory=CancellationToken)
    created_at: float = field(default_factory=time.time)
    meta: dict = field(default_factory=dict)

    @property
    def expired(self) -> bool:
        return self.deadline is not None and time.time() > self.deadline

    @property
    def cancelled(self) -> bool:
        return self.cancellation.cancelled
