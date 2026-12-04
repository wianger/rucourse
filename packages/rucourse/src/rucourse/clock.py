from __future__ import annotations

import asyncio
import heapq
from collections import deque
from collections.abc import AsyncGenerator, Coroutine
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from itertools import count
from statistics import median
from timeit import default_timer as timer
from typing import Any, Protocol


class Clock(Protocol):
    """Every reading of time a run makes, in one place.

    Nothing in a run calls the standard library's clocks directly. That is not
    tidiness: a round is aimed at a second, and the only way to prove it lands
    there is to run whole hours of it under a clock that answers instantly.
    A module that reaches for ``datetime.now()`` behind this protocol cannot be
    simulated, and the timing bugs that cost whole nights are exactly the ones
    that only appear hours in.
    """

    def now(self) -> datetime:
        """Local wall-clock time. Never the server's -- see `ServerClock`."""
        ...

    def monotonic(self) -> float:
        """Seconds from an arbitrary origin, for measuring an elapsed stretch.

        Immune to the wall clock being corrected underneath a run, which
        ``now()`` is not.
        """
        ...

    async def sleep(self, seconds: float) -> None:
        """Wait, in whatever passes for time under this clock."""
        ...


class SystemClock:
    """The real clock: this machine's, in real time."""

    def now(self) -> datetime:
        return datetime.now()

    def monotonic(self) -> float:
        return timer()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


class ServerClock:
    """How far the academic system's clock is from this machine's.

    Seats are released on the server's clock, not on ours, and a round is aimed
    at a specific second. A local clock that is a second or two off aims the
    whole window at the wrong moment, so every response is used to correct it:
    ``Date`` is on all of them and costs nothing to read.

    It *holds* a `Clock` rather than *being* one. The two are not
    interchangeable: window aiming is server time, a stop time is local time,
    and a type that could stand in for either would let them be mixed at
    precisely the call sites where mixing them is the bug. See ADR-0002.
    """

    def __init__(self, clock: Clock | None = None, samples: int = 9) -> None:
        self._clock: Clock = clock or SystemClock()
        self._offsets: deque[float] = deque(maxlen=samples)

    def local_time(self) -> float:
        """A raw local reading, in epoch seconds, to pair with a ``Date``.

        Wall clock, not monotonic: it is being compared against the server's
        wall clock, and only this class has any business making that comparison.
        """
        return self._clock.now().timestamp()

    def observe(
        self,
        date_header: str | None,
        *,
        sent_at: float,
        received_at: float,
    ) -> None:
        """Record one (server time, local time) pair from a response."""
        if not date_header:
            return
        try:
            server = parsedate_to_datetime(date_header)
        except (TypeError, ValueError):
            return
        if server.tzinfo is None:
            server = server.replace(tzinfo=UTC)
        # Date is truncated to the second, so the real instant is uniformly
        # somewhere in [Date, Date + 1); the midpoint is the best guess. Local
        # time is taken as the middle of the round trip for the same reason.
        server_at = server.timestamp() + 0.5
        self._offsets.append(server_at - (sent_at + received_at) / 2)

    @property
    def offset(self) -> float:
        """Seconds to add to local time to get server time."""
        if not self._offsets:
            return 0.0
        # Median, not mean: one request that queued behind a slow server would
        # otherwise drag the estimate along with it.
        return median(self._offsets)

    @property
    def samples(self) -> int:
        return len(self._offsets)

    def now(self) -> datetime:
        """Server wall-clock time, as best we can estimate it."""
        return self._clock.now() + timedelta(seconds=self.offset)


DEFAULT_START = datetime(2026, 9, 10, 12, 0, 0)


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

    async def run[T](
        self,
        coro: Coroutine[Any, Any, T],
        *,
        settle_turns: int = 3,
    ) -> T:
        """Run one coroutine to completion in simulated time."""
        async with self.running(settle_turns):
            return await coro
