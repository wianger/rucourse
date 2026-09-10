from __future__ import annotations

import asyncio
import heapq
from collections.abc import AsyncGenerator, Coroutine
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from itertools import count
from typing import Any, TypeVar

# An arbitrary but fixed wall-clock origin. Simulated runs must not drift with
# the calendar: a round is placed by minute-of-hour, and a start time that
# changed with the day would make a failure reproduce only on the day it was
# found.
DEFAULT_START = datetime(2026, 9, 10, 12, 0, 0)

T = TypeVar("T")


class FakeClock:
    """A `Clock` in which waiting costs nothing.

    A whole night of rounds is eight hours of mostly sleeping. Simulating it in
    real time would be useless, so `sleep` does not wait: it parks the caller
    and lets the clock jump straight to the earliest deadline anyone is waiting
    on, once every other task has had the chance to park too.

    That "once everyone has parked" is the whole trick, and it holds only while
    every wait in the system goes through this clock. Code that reaches for
    `asyncio.sleep` directly will be jumped over rather than waited for.
    """

    def __init__(self, start: datetime = DEFAULT_START) -> None:
        self._start = start
        self._elapsed = 0.0
        self._waiters: list[tuple[float, int, asyncio.Future[None]]] = []
        self._order = count()

    def now(self) -> datetime:
        return self._start + timedelta(seconds=self._elapsed)

    def monotonic(self) -> float:
        return self._elapsed

    async def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            # Still yield: a zero wait that never gave up control would let a
            # tight loop starve every other task in the run.
            await asyncio.sleep(0)
            return
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        heapq.heappush(
            self._waiters,
            (self._elapsed + seconds, next(self._order), future),
        )
        await future

    @property
    def elapsed(self) -> float:
        return self._elapsed

    def advance(self, seconds: float) -> None:
        """Move the clock forward by hand, waking whatever that reaches."""
        self._elapsed += max(seconds, 0.0)
        self._wake_due()

    def advance_to_next_deadline(self) -> bool:
        """Jump to the earliest pending wait. False when nobody is waiting."""
        self._drop_cancelled()
        if not self._waiters:
            return False
        self._elapsed = max(self._elapsed, self._waiters[0][0])
        self._wake_due()
        return True

    def _drop_cancelled(self) -> None:
        # A cancelled waiter still holds its place at the front of the heap and
        # would otherwise pin the clock to a deadline nobody is waiting for.
        while self._waiters and self._waiters[0][2].cancelled():
            heapq.heappop(self._waiters)

    def _wake_due(self) -> None:
        while self._waiters and self._waiters[0][0] <= self._elapsed:
            _deadline, _order, future = heapq.heappop(self._waiters)
            if not future.done():
                future.set_result(None)

    async def _pump(self, settle_turns: int) -> None:
        """Advance the clock whenever the run has nothing left to do now.

        There is no way to ask asyncio "is any task runnable?", so we approximate
        it: yield a few times, and if the only thing anyone is doing by then is
        waiting on this clock, time may safely move.
        """
        while True:
            for _ in range(settle_turns):
                await asyncio.sleep(0)
            if not self.advance_to_next_deadline():
                await asyncio.sleep(0)

    @asynccontextmanager
    async def running(self, settle_turns: int = 3) -> AsyncGenerator[FakeClock]:
        """Drive the clock for as long as the block runs."""
        pump = asyncio.create_task(self._pump(settle_turns))
        try:
            yield self
        finally:
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)

    async def run(
        self,
        coro: Coroutine[Any, Any, T],
        *,
        settle_turns: int = 3,
    ) -> T:
        """Run one coroutine to completion in simulated time."""
        async with self.running(settle_turns):
            return await coro
