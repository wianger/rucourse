from __future__ import annotations

import asyncio
from timeit import default_timer as timer


class RateLimiter:
    """Paces request *launches*, not completions.

    Launching is what this can control; how quickly the academic system
    answers is its own business. Spacing launches evenly rather than firing
    them in clumps is also what keeps a round from looking like an attack.
    """

    def __init__(self, rate: float) -> None:
        self.rate = max(rate, 0.001)
        self._next_at = timer()

    def set_rate(self, rate: float) -> None:
        self.rate = max(rate, 0.001)

    async def wait(self) -> None:
        now = timer()
        if self._next_at > now:
            await asyncio.sleep(self._next_at - now)
        self._next_at = max(self._next_at, timer()) + 1 / self.rate
