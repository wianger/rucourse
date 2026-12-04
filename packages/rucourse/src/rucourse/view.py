from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .window import Phase


@dataclass(frozen=True, slots=True)
class CourseRow:
    """One Course as the screen shows it."""

    position: int
    """Preference position, counting from 1."""
    name: str
    sent: int
    no_seats: int
    refused: int
    undelivered: int
    last_reply: str
    resolved: bool
    selected: bool


@dataclass(frozen=True, slots=True)
class RoundRow:
    """One finished Round, as the Rounds panel and the timeline show it."""

    index: int
    opened_at: datetime
    """Local clock."""
    mark: datetime | None
    """Server clock; None for a Burst."""
    sent: int
    peak_sent: int
    best_latency: float | None
    first_notable: float | None
    """Seconds past the mark when the first reply other than "no seats" landed."""
    won: int
    breakdown: str
    """Every reply, by what it said, commonest first."""


@dataclass(frozen=True, slots=True)
class RunView:
    """Everything the dashboard draws, taken in one go.

    The runner builds one of these per tick and the dashboard renders only
    this, so the screen never reaches into a collaborator mid-update -- and a
    test can hand the dashboard a view for any Phase and read the frame back.
    """

    now: datetime
    """Local clock. Every time on screen is on this clock; see ADR-0002."""
    phase: Phase
    bursting: bool
    """A Shoulder aimed at nothing: shown as BURST, not SHOULDER."""
    release_at: datetime | None
    """The Seat release the open or next Window is aimed at, projected onto
    the Local clock for display. None during a Burst or once finished."""
    resume_at: datetime | None
    """When Rounds resume, while in Closure."""
    activity: str | None
    """Which Interlude job is running, while one is."""
    session_checked_at: datetime | None
    session_renewing: bool
    session_lost: bool
    offset: float
    """Server clock minus Local clock, in seconds."""
    elapsed: float
    stop_time: datetime | None
    total_requests: int
    round_index: int
    round_sent: int
    inflight: int
    sent_rate: float
    accepted_rate: float
    target_rate: float
    courses: tuple[CourseRow, ...]
    rounds: tuple[RoundRow, ...]
    """The most recent finished Rounds, newest first."""
    wins: tuple[str, ...]
    """Course names won, in the order the news arrived."""
    rehearsal: bool = False
    next_probe: datetime | None = None
    """When the Closure is next probed, while in one."""
    holding_for: datetime | None = None
    """The Start time, while the run is holding for `--from`."""

    @property
    def closed(self) -> bool:
        return self.resume_at is not None

    @property
    def sending(self) -> bool:
        return self.phase in (Phase.SHOULDER, Phase.PEAK)
