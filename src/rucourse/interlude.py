from __future__ import annotations

import logging
from datetime import datetime, timedelta

from ruclogin import AUTOMATIC_SIGN_IN_SECONDS

from .client import CourseClient
from .clock import Clock, ServerClock
from .session import CHECK_TIMEOUT_SECONDS, SessionKeeper
from .window import OPENS_BEFORE_MARK, RoundWindow

LOGGER = logging.getLogger("rucourse")

# What a check may cost at worst: its own timeout, then a sign-in.
CHECK_BUDGET = CHECK_TIMEOUT_SECONDS + AUTOMATIC_SIGN_IN_SECONDS


class Interlude:
    """The stretch between two Windows, and the one job that has to fit in it.

    The session is checked once, at the start of the wait where there is the
    most room, and not at all when the sign-in it might call for would not be
    over before the next Window. See ADR-0005.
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
        """The Start time, while the run is holding for it."""

    async def hold(
        self, start_time: datetime, *, stop_time: datetime | None = None
    ) -> None:
        """One long Interlude before the first Window: sit out `--from`.

        On the Local clock, unlike a Window wait: a Start time is the user's
        morning, not the academic system's.
        """
        until = start_time - timedelta(seconds=OPENS_BEFORE_MARK)
        if stop_time is not None:
            until = min(until, stop_time)
        self.holding_for = start_time
        try:
            while (left := (until - self.clock.now()).total_seconds()) > 0:
                await self.clock.sleep(left)
        finally:
            self.holding_for = None

    async def wait(
        self, client: CourseClient, *, stop_time: datetime | None = None
    ) -> None:
        """Sit out the stretch before the next Window, if there is one."""
        seconds = self.window.wait_seconds()
        if stop_time is not None:
            # `--until 08:00` means 08:00, not the next Window after it.
            seconds = min(seconds, (stop_time - self.clock.now()).total_seconds())
        if seconds <= 0:
            return
        LOGGER.info("Idle for %.0fs", seconds)
        # A deadline, not a sum of sleeps, because the check spends time too;
        # and on the *server's* clock, which is where the Window is.
        deadline = self.server_clock.now() + timedelta(seconds=seconds)
        if seconds > CHECK_BUDGET:
            await self.session.check(client)
        while (left := (deadline - self.server_clock.now()).total_seconds()) > 0:
            await self.clock.sleep(left)
