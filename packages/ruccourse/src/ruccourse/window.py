from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from .clock import Clock, ServerClock, SystemClock
from .settings import CourseSettings

LOGGER = logging.getLogger("ruccourse")


class RoundWindow:
    """When to send, and what to do while waiting to.

    Every timing rule lives here: the window opens ``round_lead_seconds`` before
    each round mark on the *server's* clock and stays open for
    ``round_window_seconds``. Between rounds the session is re-checked and the
    connection pool is opened, both timed so that neither can run past the
    moment the window opens -- overshooting it is the difference between a round
    that sends and one that sends nothing.

    Two clocks, deliberately: the window is aimed on the server's, because that
    is where seats are released, while waiting and displaying happen on ours.
    See ADR-0002.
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
        self.idle_until: datetime | None = None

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

    def next_open(self) -> datetime:
        """Local wall-clock time of the next opening, for display."""
        return self.clock.now() + timedelta(seconds=self.wait_seconds())

    def schedule(self) -> str:
        """One line describing the rhythm, for the run header."""
        return (
            f"every {self.settings.round_interval_minutes}min, "
            f"{self.settings.round_window_seconds}s per round, "
            f"opening {self.settings.round_lead_seconds}s before the mark"
        )

    async def idle(
        self,
        wait_seconds: float,
        *,
        refresh: Callable[[], Awaitable[None]],
        warm_up: Callable[[], Awaitable[None]],
    ) -> None:
        """Wait out *wait_seconds*, refreshing the session and warming the pool."""
        next_run = self.clock.now() + timedelta(seconds=wait_seconds)
        if wait_seconds >= 1:
            LOGGER.info(
                "Idle for %.0fs, next round at %s",
                wait_seconds,
                next_run.strftime("%H:%M:%S"),
            )
        self.idle_until = next_run
        # Count down against a deadline, not by subtracting each sleep: a cookie
        # check is a network round trip, and charging only the sleep to the
        # budget overshot the window by a third -- long enough to sleep through
        # the start of the round and never send a single request.
        #
        # The deadline is held on the *server's* clock rather than as a fixed
        # local instant, because it is set at the moment that clock is least
        # well known -- before the first round of a run, not known at all -- and
        # every reply that lands during the wait sharpens the estimate. A fixed
        # local deadline keeps the original error for the whole wait: with a
        # server a few seconds ahead, the tail reserved for the last session
        # check, and the warm-up behind it, both land after the window has
        # already opened.
        deadline = self.server_clock.now() + timedelta(seconds=wait_seconds)
        # A check that hangs runs until its own timeout, so only start one that
        # still fits. Anything less and the last check of a round overruns the
        # moment it was meant to protect.
        reserve = (
            self.settings.cookies_check_interval_seconds
            + self.settings.cookies_check_timeout_seconds
        )
        warmup_at = self.settings.connection_warmup_seconds
        warmed = warmup_at <= 0
        try:
            while True:
                # The smaller of the fixed budget and what the window now says
                # is left. The budget alone cannot be trusted for the whole
                # wait: it is fixed at the moment the server's clock is least
                # well known -- before a run's first round, not at all -- and
                # every reply that lands during the wait sharpens the estimate.
                # Taking the minimum keeps the original overshoot protection
                # and still moves the target in when the aim turns out to have
                # been late.
                remaining = (deadline - self.server_clock.now()).total_seconds()
                if remaining <= 0:
                    return
                if not warmed and remaining <= warmup_at:
                    # Opening connections now costs seconds that the first
                    # requests of the round would otherwise spend themselves.
                    warmed = True
                    await warm_up()
                    continue
                if remaining <= reserve:
                    # No room for another check: sleep to the warm-up point, or
                    # to the end of the window once that is behind us.
                    await self.clock.sleep(remaining - (0.0 if warmed else warmup_at))
                    continue
                await self.clock.sleep(self.settings.cookies_check_interval_seconds)
                await refresh()
        finally:
            self.idle_until = None
