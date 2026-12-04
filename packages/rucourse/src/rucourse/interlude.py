from __future__ import annotations

import logging
from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime, timedelta

from .client import CourseClient
from .clock import Clock, ServerClock
from .session import CHECK_TIMEOUT_SECONDS, MID_RUN_SIGN_IN_SECONDS, SessionKeeper
from .window import OPENS_BEFORE_MARK, RoundWindow

LOGGER = logging.getLogger("rucourse")

# How long before the Window to open connections: DNS, TCP and TLS take seconds.
WARMUP_SECONDS = 8.0
# What a check may cost at worst: its own timeout, then a sign-in.
CHECK_BUDGET = CHECK_TIMEOUT_SECONDS + MID_RUN_SIGN_IN_SECONDS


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
        window: RoundWindow,
        clock: Clock,
        server_clock: ServerClock,
        session: SessionKeeper,
    ) -> None:
        self.window = window
        self.clock = clock
        self.server_clock = server_clock
        self.session = session
        self.holding_for: datetime | None = None
        """The Start time, while the run is holding for it: no Round is aimed
        before this Local-clock instant."""
        self.activity: str | None = None
        """Which of the Interlude's two jobs is running, while one is. The
        answer to "is it stuck?", which is what a watcher asks of a wait."""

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
        release = start_time - timedelta(seconds=OPENS_BEFORE_MARK + WARMUP_SECONDS)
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

    async def _count_down(
        self, wait_seconds: float, client: CourseClient, *, warming: bool
    ) -> None:
        LOGGER.info("Idle for %.0fs", wait_seconds)
        # A deadline, not a sum of sleeps, because the jobs below spend time
        # too; and on the *server's* clock, because every reply that lands
        # during the wait sharpens that estimate.
        deadline = self.server_clock.now() + timedelta(seconds=wait_seconds)
        # The check goes first, where there is the most room, and only if the
        # sign-in it might call for would also fit.
        if wait_seconds > CHECK_BUDGET + WARMUP_SECONDS:
            with self._doing("checking session"):
                await self.session.check(client)
        # A wait too short for a warm-up follows a round whose connections are
        # still open.
        if warming and wait_seconds >= WARMUP_SECONDS:
            await self._sleep_until(deadline - timedelta(seconds=WARMUP_SECONDS))
            with self._doing("opening connections"):
                await client.warm_up()
        await self._sleep_until(deadline)

    async def _sleep_until(self, deadline: datetime) -> None:
        while (left := (deadline - self.server_clock.now()).total_seconds()) > 0:
            await self.clock.sleep(left)

    @contextmanager
    def _doing(self, activity: str) -> Generator[None]:
        self.activity = activity
        try:
            yield
        finally:
            self.activity = None
