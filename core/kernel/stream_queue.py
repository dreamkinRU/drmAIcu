# -*- coding: utf-8 -*-
"""5.0.0 Stage 3: BoundedStreamQueue — ограниченная очередь стрима с backpressure.

Заменяет неограниченную asyncio.Queue() в provider stream: при переполнении
put() блокируется (backpressure) вместо роста памяти.
"""
import asyncio
from typing import Any, Optional


class BoundedStreamQueue:
    def __init__(self, maxsize: int = 1000) -> None:
        if maxsize <= 0:
            raise ValueError('maxsize must be positive')
        self._q: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        self.maxsize = maxsize
        self.dropped = 0

    async def put(self, item: Any, timeout: Optional[float] = None) -> bool:
        """True если поставлено; при таймауте возвращает False (backpressure signal)."""
        try:
            if timeout is None:
                await self._q.put(item)
            else:
                await asyncio.wait_for(self._q.put(item), timeout)
            return True
        except asyncio.TimeoutError:
            return False

    def put_nowait(self, item: Any) -> bool:
        """Синхронная постановка из thread-воркера: при переполнении дропает (bounded, без роста памяти)."""
        try:
            self._q.put_nowait(item)
            return True
        except asyncio.QueueFull:
            self.dropped += 1
            return False

    async def get(self) -> Any:
        return await self._q.get()

    def qsize(self) -> int:
        return self._q.qsize()

    def empty(self) -> bool:
        return self._q.empty()

    def full(self) -> bool:
        return self._q.full()
