# -*- coding: utf-8 -*-
"""5.0.0 Stage 3: тесты ядра — RunContext / CancellationToken / BoundedStreamQueue.

Запуск: python -m pytest tests/test_kernel_5_0.py -q
"""
import asyncio
import os
import sys
import time

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core.kernel import RunContext, CancellationToken, BoundedStreamQueue  # noqa: E402
from core.kernel.run_context import CancelledError  # noqa: E402


class TestRunContext:
    def test_defaults_unique_ids(self):
        a, b = RunContext(), RunContext()
        assert a.task_id != b.task_id
        assert a.trace_id != b.trace_id
        assert len(a.task_id) == 32

    def test_deadline_expiry(self):
        ctx = RunContext(deadline=time.time() - 1)
        assert ctx.expired is True
        assert RunContext().expired is False

    def test_cancellation(self):
        ctx = RunContext()
        assert ctx.cancelled is False
        ctx.cancellation.cancel()
        assert ctx.cancelled is True
        with pytest.raises(CancelledError):
            ctx.cancellation.throw_if_cancelled()

    def test_token_independent(self):
        t = CancellationToken()
        t.cancel()
        assert t.cancelled is True


class TestBoundedStreamQueue:
    def test_put_get_fifo(self):
        async def main():
            q = BoundedStreamQueue(maxsize=4)
            assert await q.put('a') is True
            assert await q.put('b') is True
            assert await q.get() == 'a'
            assert await q.get() == 'b'
            assert q.empty()
        asyncio.run(main())

    def test_backpressure_timeout(self):
        async def main():
            q = BoundedStreamQueue(maxsize=1)
            assert await q.put('x') is True
            assert q.full()
            assert await q.put('y', timeout=0.05) is False
            assert await q.get() == 'x'
        asyncio.run(main())

    def test_invalid_maxsize(self):
        with pytest.raises(ValueError):
            BoundedStreamQueue(maxsize=0)

    def test_put_nowait_drops_when_full(self):
        q = BoundedStreamQueue(maxsize=1)
        assert q.put_nowait('a') is True
        assert q.put_nowait('b') is False  # bounded: дроп, без роста памяти
        assert q.dropped == 1
        assert q.qsize() == 1


class TestEngineWiring:
    def test_engine_exposes_kernel_facade(self):
        import agent_engine
        assert agent_engine.KERNEL_FACADE[0] is RunContext
        assert agent_engine.KERNEL_FACADE[1] is BoundedStreamQueue
