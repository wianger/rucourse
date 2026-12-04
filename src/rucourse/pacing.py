from __future__ import annotations

import asyncio

from .clock import Clock, SystemClock


class RateLimiter:
    """Paces request *launches*, not completions.

    Launching is what this can control; how quickly the academic system
    answers is its own business. Spacing launches evenly rather than firing
    them in clumps is also what keeps a round from looking like an attack.
    """

    def __init__(self, rate: float, clock: Clock | None = None) -> None:
        self.rate = max(rate, 0.001)
        self.clock: Clock = clock or SystemClock()
        self._next_at = self.clock.monotonic()
        # One waiter at a time: several sleeping until the same moment would
        # all leave on it.
        self._turn = asyncio.Lock()

    def set_rate(self, rate: float) -> None:
        self.rate = max(rate, 0.001)

    async def wait(self) -> None:
        async with self._turn:
            now = self.clock.monotonic()
            if self._next_at > now:
                await self.clock.sleep(self._next_at - now)
            self._next_at = max(self._next_at, self.clock.monotonic()) + 1 / self.rate
