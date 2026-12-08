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


class TestHistoryEntry:
    def test_build_run_entry_shape(self):
        from core.kernel import build_run_entry
        e = build_run_entry('stream', 'ollama', 'qwen', 1.234, 0.5, 42, 30.0, {'k': 1})
        assert e['mode'] == 'stream' and e['provider'] == 'ollama'
        assert e['elapsed_sec'] == 1.23 and e['ttft_sec'] == 0.5
        assert e['tokens'] == 42 and e['tps'] == 30.0 and e['provenance'] == {'k': 1}

    def test_build_run_entry_defaults(self):
        from core.kernel import build_run_entry
        e = build_run_entry(None, None, None, None, None, None, None)
        assert e['mode'] == 'task' and e['provenance'] == {} and e['tokens'] == 0


class TestProviderCandidates:
    def test_local_first_order(self):
        from core.kernel import build_candidates
        prov = {k: True for k in ('ollama', 'lmstudio', 'bionic', 'strata', 'llamacpp',
                                  'groq', 'openrouter', 'gemini', 'together', 'huggingface')}
        c = build_candidates(prov)
        assert c[0]['provider'] == 'ollama'
        assert all(x['provider'] != 'groq' for x in c[:2])

    def test_cloud_only_when_enabled(self):
        from core.kernel import build_candidates
        base = {k: False for k in ('ollama', 'lmstudio', 'bionic', 'strata', 'llamacpp',
                                    'groq', 'openrouter', 'gemini', 'together', 'huggingface')}
        assert build_candidates(base) == []
        base['groq'] = True
        assert build_candidates(base)
        assert all(x['provider'] == 'groq' for x in build_candidates(base))

    def test_judge_fallback_local(self):
        from core.kernel import build_judge_model
        off = {k: False for k in ('ollama', 'groq', 'openrouter', 'together')}
        assert build_judge_model(off)['provider'] == 'ollama'


class TestResolveTarget:
    def test_explicit_model_passthrough(self):
        import asyncio
        from core.kernel import aresolve_target
        p, m = asyncio.run(aresolve_target({}, [], 'Ollama', 'my-model'))
        assert p == 'ollama' and m == 'my-model'

    def test_default_from_candidates(self):
        import asyncio
        from core.kernel import aresolve_target
        cands = [{"provider": "ollama", "model": "qwen2.5-coder:1.5b", "name": "x"}]
        p, m = asyncio.run(aresolve_target({}, cands, None, None))
        assert p == 'ollama' and m == 'qwen2.5-coder:1.5b'

    def test_default_fallback(self):
        import asyncio
        from core.kernel import aresolve_target
        p, m = asyncio.run(aresolve_target({}, [], 'openrouter', ''))
        assert m == 'qwen2.5-coder:1.5b'

    def test_local_default(self):
        import asyncio
        from core.kernel import aresolve_target
        p, m = asyncio.run(aresolve_target({}, [], 'lmstudio', ''))
        assert p == 'lmstudio' and m == 'default'


class TestStreamWiring52:
    """5.2: все ollama-стримы (stream_task/all-fallback, stream_pipeline) на RunContext + BoundedStreamQueue."""

    @staticmethod
    def _collect(agen):
        async def run():
            out = []
            async for ev in agen:
                out.append(ev)
            return out
        return asyncio.run(run())

    def test_fallback_sets_and_cancels_run_context(self):
        import agent_engine
        e = agent_engine.AgentEngine({}, log_callback=lambda *a, **kw: None)
        e._get_candidates = lambda: [{"provider": "ollama", "model": "m1", "name": "m1"}]

        def fake_chat(model, messages, stream=False, **kw):
            assert stream is True
            return iter([{"message": {"content": "ok"}}])

        e._ollama.chat = fake_chat
        evs = self._collect(e.stream_task("hi", provider="all"))
        kinds = [x["type"] for x in evs]
        assert "chunk" in kinds and kinds[-1] == "done"
        ctx = e.last_run_context
        assert isinstance(ctx, RunContext)
        assert ctx.cancelled is True

    def test_pipeline_ollama_step_sets_and_cancels_run_context(self):
        import agent_engine
        e = agent_engine.AgentEngine({}, log_callback=lambda *a, **kw: None)

        def fake_chat(model, messages, stream=False, **kw):
            assert stream is True
            return iter([{"message": {"content": "part1"}}, {"message": {"content": "part2"}}])

        e._ollama.chat = fake_chat
        evs = self._collect(e.stream_pipeline("hi", [{"provider": "ollama", "model": "m1", "name": "s1"}]))
        kinds = [x["type"] for x in evs]
        assert kinds[0] == "step_start"
        assert "step_chunk" in kinds and "step_done" in kinds and "meta" in kinds and kinds[-1] == "done"
        assert "".join(x["content"] for x in evs if x["type"] == "step_chunk") == "part1part2"
        ctx = e.last_run_context
        assert isinstance(ctx, RunContext)
        assert ctx.cancelled is True
