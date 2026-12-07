from datetime import datetime, timedelta
from enum import Enum

from .clock import ServerClock

# A request takes a moment to arrive, and the server's clock is known to within
# about half a second, so the Window opens a little before the mark.
OPENS_BEFORE_MARK = 3
LASTS = 10


class Phase(Enum):
    """Where a run stands with respect to sending."""

    INTERLUDE = "interlude"
    """Between Windows: nothing may be sent."""
    SENDING = "sending"
    """Inside a Window."""
    FINISHED = "finished"
    """The run is over, whatever is still pending."""


class RoundWindow:
    """When requests may be sent: the few seconds around each Mark.

    Aimed on the *server's* clock, the one the academic system runs on.
    See ADR-0002.
    """

    def __init__(self, interval_minutes: int, server_clock: ServerClock) -> None:
        self.interval_minutes = interval_minutes
        self.server_clock = server_clock

    def _past_mark(self) -> float:
        """Seconds since the last mark, on the server's clock."""
        now = self.server_clock.now()
        return (
            (now.minute % self.interval_minutes) * 60
            + now.second
            + now.microsecond / 1_000_000
        )

    def _position(self) -> float:
        """Seconds since the window last opened."""
        return (self._past_mark() + OPENS_BEFORE_MARK) % (self.interval_minutes * 60)

    def wait_seconds(self) -> float:
        """Seconds until the window opens; 0 while it is open."""
        position = self._position()
        return 0.0 if position < LASTS else self.interval_minutes * 60 - position

    def seconds_left(self) -> float:
        """Seconds until the open window closes; 0 outside one."""
        return max(0.0, LASTS - self._position())

    def phase(self) -> Phase:
        """Never finished -- that is the run's to say."""
        return Phase.INTERLUDE if self.wait_seconds() else Phase.SENDING

    def seconds_to_next_mark(self) -> float:
        """Seconds until the next mark that is still ahead."""
        return self.interval_minutes * 60 - self._past_mark()

    def mark(self) -> datetime:
        """The Mark the open or next window is aimed at, on server time."""
        position = self._position()
        if position >= LASTS:
            position -= self.interval_minutes * 60
        return self.server_clock.now() + timedelta(seconds=OPENS_BEFORE_MARK - position)
