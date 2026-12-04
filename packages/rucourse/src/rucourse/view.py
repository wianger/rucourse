from __future__ import annotations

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
    release_at: datetime | None
    """The Seat release the open or next Window is aimed at. None once finished."""
    resume_at: datetime | None
    """When Rounds resume, while in Closure."""
    next_probe: datetime | None
    """When the Closure is next probed, while in one."""
    holding_for: datetime | None
    """The Start time, while the run is holding for `--from`."""
    activity: str | None
    """Which Interlude job is running, while one is."""
    session_checked_at: datetime | None
    session_renewing: bool
    session_lost: bool
    elapsed: float
    stop_time: datetime | None
    total_requests: int
    rounds: int
    courses: tuple[CourseTally, ...]
    wins: tuple[str, ...]
    """Course names won, in the order the news arrived."""
