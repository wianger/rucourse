from __future__ import annotations

import logging
from datetime import datetime, timedelta
from enum import Enum

from .clock import Clock, ServerClock, SystemClock
from .settings import PEAK_LEAD_SECONDS, CourseSettings

LOGGER = logging.getLogger("ruccourse")


class Phase(Enum):
    """Where a run stands with respect to sending, the one question a Round
    asks. INTERLUDE and FINISHED both stop it; the difference is whether
    there is a next Round to wait for."""

    INTERLUDE = "interlude"
    """Between Windows: nothing may be sent. Not "closed" -- that word
    belongs to the Closure, when the academic system itself has gone."""
    SHOULDER = "shoulder"
    """Inside the Window, at the ordinary pace."""
    PEAK = "peak"
    """Around the mark, at the hard limit."""
    FINISHED = "finished"
    """The run is over, whatever is still pending."""


class RoundWindow:
    """When requests may be sent, and nothing else.

    The window opens ``round_lead_seconds`` before each round mark on the
    *server's* clock and stays open for ``round_window_seconds``. That is the
    whole of it: every question here has an answer that is a pure function of
    the settings and the time, which is what makes the rules provable in
    isolation. What to *do* while waiting for the next one is the Interlude's
    job, and used to be here -- where it made a geometry that is never wrong
    share a file with the countdown that has been wrong four times.

    Two clocks, deliberately: the window is aimed on the server's, because that
    is where seats are released, while what is displayed is on ours. See
    ADR-0002.
    """

    def __init__(
        self,
        settings: CourseSettings,
        server_clock: ServerClock,
        clock: Clock | None = None,
    ) -> None:
        self.settings = settings
        self.server_clock = server_clock
        self.clock: Clock = clock or SystemClock()

    @property
    def period_seconds(self) -> int:
        return self.settings.round_interval_minutes * 60

    def position(self) -> float:
        """Seconds since the window last opened, on the server's clock."""
        now = self.server_clock.now()
        elapsed = (
            (now.minute % self.settings.round_interval_minutes) * 60
            + now.second
            + now.microsecond / 1_000_000
        )
        return (elapsed + self.settings.round_lead_seconds) % self.period_seconds

    def wait_seconds(self) -> float:
        """Seconds until the window opens; 0 while it is open."""
        position = self.position()
        if position < self.settings.round_window_seconds:
            return 0.0
        return self.period_seconds - position

    def is_open(self) -> bool:
        return self.wait_seconds() <= 0

    def in_peak(self) -> bool:
        """Inside the Peak: the stretch around the mark where seats appear."""
        position = self.position()
        if position >= self.settings.round_window_seconds:
            return False
        past_mark = position - self.settings.round_lead_seconds
        start = -PEAK_LEAD_SECONDS
        return start <= past_mark < start + self.settings.peak_seconds

    def phase(self) -> Phase:
        """The Window's own answer: interlude, shoulder or peak. Never
        finished -- that is the run's to say."""
        if not self.is_open():
            return Phase.INTERLUDE
        return Phase.PEAK if self.in_peak() else Phase.SHOULDER

    def mark(self) -> datetime:
        """The Seat release the open -- or next -- window is aimed at.

        On the server's clock, because that is the clock seats are released
        on; this is what a reply's "seconds past the mark" is measured from.
        """
        position = self.position()
        if position >= self.settings.round_window_seconds:
            # Waiting: the mark is the next one, a period on from the last.
            position -= self.period_seconds
        return self.server_clock.now() + timedelta(
            seconds=self.settings.round_lead_seconds - position
        )

    def next_open(self) -> datetime:
        """Local wall-clock time of the next opening, for display."""
        return self.clock.now() + timedelta(seconds=self.wait_seconds())

    def schedule(self) -> str:
        """One line describing the rhythm, for the run header."""
        peak = (
            f", peaking at {self.settings.peak_requests_per_second:g} req/s "
            f"for {self.settings.peak_seconds}s around the mark"
            if self.settings.peak_seconds
            else ""
        )
        return (
            f"every {self.settings.round_interval_minutes}min, "
            f"{self.settings.round_window_seconds}s per round, "
            f"opening {self.settings.round_lead_seconds}s before the mark{peak}"
        )
