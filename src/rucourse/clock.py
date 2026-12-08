import asyncio
from collections import deque
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from statistics import median
from timeit import default_timer as timer
from typing import Protocol

# Enough replies that one slow one cannot move the median far.
OFFSET_SAMPLES = 9


class Clock(Protocol):
    """Every reading of time a run makes, in one place.

    Nothing in a run calls the standard library's clocks directly, so hours of
    a run can be tested under a fake clock that answers instantly.
    """

    def now(self) -> datetime:
        """Local wall-clock time. Never the server's -- see `ServerClock`."""
        ...

    def monotonic(self) -> float:
        """Seconds from an arbitrary origin; immune to wall-clock corrections."""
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

    Seats are released on the server's clock, so every response's ``Date`` is
    used to estimate the offset. It *holds* a `Clock` rather than being one, so
    server and local time cannot be mixed up. See ADR-0002.
    """

    def __init__(self, clock: Clock | None = None) -> None:
        self._clock: Clock = clock or SystemClock()
        self._offsets: deque[float] = deque(maxlen=OFFSET_SAMPLES)

    def local_time(self) -> float:
        """A raw local wall-clock reading, in epoch seconds, to pair with a Date."""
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
        except TypeError, ValueError:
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
