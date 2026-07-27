from __future__ import annotations

from collections import deque
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from statistics import median


class ServerClock:
    """How far the academic system's clock is from this machine's.

    Seats are released on the server's clock, not on ours, and a round is aimed
    at a specific second. A local clock that is a second or two off aims the
    whole window at the wrong moment, so every response is used to correct it:
    ``Date`` is on all of them and costs nothing to read.
    """

    def __init__(self, samples: int = 9) -> None:
        self._offsets: deque[float] = deque(maxlen=samples)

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
        return datetime.now() + timedelta(seconds=self.offset)
