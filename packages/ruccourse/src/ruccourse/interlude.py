from __future__ import annotations

import logging
from datetime import datetime, timedelta

from .client import CourseClient
from .clock import Clock, ServerClock
from .session import SessionKeeper
from .settings import CourseSettings
from .window import RoundWindow

LOGGER = logging.getLogger("ruccourse")


class Interlude:
    """The stretch between two Windows, and the work that has to fit in it.

    Nothing is sent here, which makes it sound like the easy part. It is the
    opposite: every timing bug this tool has had lived in this stretch, because
    two jobs have to be finished before the next Window opens and neither one
    can be interrupted once started. A session check is a network round trip
    that runs to its own timeout, and the sign-in it may call for takes
    longer still -- so there is exactly one, at the start of the wait, where
    there is the most room, and none at all when a sign-in could not fit.
    Opening the connection pool costs a handshake, so it is done at the end,
    close enough to the Window that the connections are still open. Start
    either too late and it is still running when the round begins -- and a
    round that begins without its requests is a round that wins nothing,
    silently, until the morning. See ADR-0005.

    So the countdown is the whole design. It is measured against a deadline
    rather than by subtracting each sleep, because the sleeps are not the only
    thing that spends the time; and the deadline is held on the server's clock,
    because it is set at the moment that clock is least well known and every
    reply landing during the wait sharpens it.
    """

    def __init__(
        self,
        *,
        settings: CourseSettings,
        window: RoundWindow,
        clock: Clock,
        server_clock: ServerClock,
        session: SessionKeeper,
    ) -> None:
        self.settings = settings
        self.window = window
        self.clock = clock
        self.server_clock = server_clock
        self.session = session
        self.idle_until: datetime | None = None
        """Local wall-clock time the next round opens, while waiting for it."""
        self.holding_for: datetime | None = None
        """The Start time, while the run is holding for it: no Round is aimed
        before this Local-clock instant."""
        self.activity: str | None = None
        """Which of the Interlude's two jobs is running, while one is. The
        answer to "is it stuck?", which is what a watcher asks of a wait."""

    @property
    def waiting(self) -> bool:
        return self.idle_until is not None

    @property
    def holding(self) -> bool:
        return self.holding_for is not None

    async def hold(
        self,
        start_time: datetime,
        *,
        stop_time: datetime | None = None,
    ) -> None:
        """One long Interlude before the first Window: sit out `--from`.

        The hold ends a lead and a warm-up before the Start time, so that the
        ordinary wait can open the pool and the Window for the first mark at
        or after it, the way it does for every other Round. No session check
        here: a Session does not outlive a long hold, and the Round will find
        that out for itself (ADR-0005).
        """
        release = start_time - timedelta(
            seconds=self.settings.round_lead_seconds
            + self.settings.connection_warmup_seconds
        )
        wait_seconds = self._capped(
            (release - self.clock.now()).total_seconds(), stop_time
        )
        if wait_seconds <= 0:
            return
        LOGGER.info(
            "Holding for %.0fs: the first round is aimed at %s",
            wait_seconds,
            start_time.strftime("%Y-%m-%d %H:%M"),
        )
        self.holding_for = start_time
        try:
            # On the Local clock, unlike a Window wait: a Start time is the
            # user's morning, not the academic system's.
            deadline = self.clock.now() + timedelta(seconds=wait_seconds)
            while (remaining := (deadline - self.clock.now()).total_seconds()) > 0:
                await self.clock.sleep(remaining)
        finally:
            self.holding_for = None

    async def wait(
        self,
        client: CourseClient,
        *,
        stop_time: datetime | None = None,
    ) -> None:
        """Sit out the stretch before the next Window, if there is one to sit out."""
        if self.window.is_open():
            return
        until_open = self.window.wait_seconds()
        wait_seconds = self._capped(until_open, stop_time)
        if wait_seconds <= 0:
            return
        # A wait the stop time cut short ends the run rather than opening a
        # round, and warming a pool for a round that will never happen only
        # pushes the stop past the second it was asked for.
        await self._count_down(wait_seconds, client, warming=wait_seconds >= until_open)

    def _capped(self, wait_seconds: float, stop_time: datetime | None) -> float:
        """Never wait past the stop time -- `--until 08:00` means 08:00."""
        if stop_time is None:
            return wait_seconds
        left = (stop_time - self.clock.now()).total_seconds()
        return min(wait_seconds, max(left, 0.0))

    async def warm_up(self, client: CourseClient) -> None:
        """Open the connection pool, and read one honest `Date` while there.

        DNS, TCP and TLS cost seconds on a cold pool -- measured at ~2.4s here.
        Paying that on the first requests of a round means arriving late for
        exactly the requests that decide whether a seat is won.
        """
        started = self.clock.monotonic()
        opened = await client.warm_up()
        LOGGER.debug(
            "Warmed %s connection(s) in %.2fs",
            opened,
            self.clock.monotonic() - started,
        )

    async def _count_down(
        self,
        wait_seconds: float,
        client: CourseClient,
        *,
        warming: bool,
    ) -> None:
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
        warmup_at = self.settings.connection_warmup_seconds if warming else 0.0
        # A wait shorter than the warm-up budget cannot fit one. Starting it
        # anyway cannot finish before the window opens, so it spends the first
        # seconds of the round on a handshake instead of on requests -- and the
        # pool it would be opening is still open, because a wait that short
        # means the last round was moments ago.
        warmed = warmup_at <= 0 or wait_seconds < warmup_at
        try:
            # The check goes first, and only if what it might call for -- a
            # sign-in -- would also fit. A check with no room to act on it
            # could only defer, and the Round will find out for itself.
            if wait_seconds > self._check_budget() + warmup_at:
                self.activity = "checking session"
                try:
                    await self.session.check(client)
                finally:
                    self.activity = None
            while True:
                remaining = (deadline - self.server_clock.now()).total_seconds()
                if remaining <= 0:
                    return
                if not warmed and remaining <= warmup_at:
                    # Opening connections now costs seconds that the first
                    # requests of the round would otherwise spend themselves.
                    warmed = True
                    self.activity = "warming connections"
                    try:
                        await self.warm_up(client)
                    finally:
                        self.activity = None
                    continue
                # Sleep to the warm-up point, or to the end of the wait once
                # that is behind us.
                await self.clock.sleep(remaining - (0.0 if warmed else warmup_at))
        finally:
            self.idle_until = None

    def _check_budget(self) -> float:
        """What a check may cost at worst: its own timeout, then a sign-in."""
        return (
            self.settings.session_check_timeout_seconds
            + self.session.reauthentication_seconds
        )
