from dataclasses import dataclass
from datetime import datetime

from .ledger import CourseTally
from .window import Phase


@dataclass(frozen=True, slots=True)
class RunView:
    """Everything the dashboard draws, taken in one go."""

    now: datetime
    """Local clock. Every time on screen is on this clock; see ADR-0002."""
    phase: Phase
    next_round_at: datetime
    """The Mark the open or next Window is aimed at, on the Local clock."""
    closed: bool
    """In Closure: probing once a mark instead of sending Rounds."""
    holding_for: datetime | None
    """The Start time, while the run is holding for `--from`."""
    session_checked_at: datetime | None
    session_renewing: bool
    session_lost: bool
    session_retrying: bool
    """A sign-in failed; the next is after the next Round. Until then every
    request comes back Session lost, whatever the last good check said."""
    elapsed: float
    stop_time: datetime | None
    total_requests: int
    rounds: int
    courses: tuple[CourseTally, ...]
    wins: tuple[str, ...]
    """Course names won, in the order the news arrived."""
