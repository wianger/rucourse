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
    that runs to its own timeout. Opening the connection pool costs a
    handshake. Start either too late and it is still running when the round
    begins -- and a round that begins without its requests is a round that wins
    nothing, silently, until the morning.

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

    @property
    def waiting(self) -> bool:
        return self.idle_until is not None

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
        # A check that hangs runs until its own timeout, so only start one that
        # still fits. Anything less and the last check of a round overruns the
        # moment it was meant to protect.
        reserve = (
            self.settings.cookies_check_interval_seconds
            + self.settings.cookies_check_timeout_seconds
        )
        warmup_at = self.settings.connection_warmup_seconds if warming else 0.0
        # A wait shorter than the warm-up budget cannot fit one. Starting it
        # anyway cannot finish before the window opens, so it spends the first
        # seconds of the round on a handshake instead of on requests -- and the
        # pool it would be opening is still open, because a wait that short
        # means the last round was moments ago.
        warmed = warmup_at <= 0 or wait_seconds < warmup_at
        try:
            while True:
                remaining = (deadline - self.server_clock.now()).total_seconds()
                if remaining <= 0:
                    return
                if not warmed and remaining <= warmup_at:
                    # Opening connections now costs seconds that the first
                    # requests of the round would otherwise spend themselves.
                    warmed = True
                    await self.warm_up(client)
                    continue
                if remaining <= reserve:
                    # No room for another check: sleep to the warm-up point, or
                    # to the end of the window once that is behind us.
                    await self.clock.sleep(remaining - (0.0 if warmed else warmup_at))
                    continue
                await self.clock.sleep(self.settings.cookies_check_interval_seconds)
                # Whether there is still room to sign in, if it turns out to be
                # needed. A sign-in is not a round trip that can be squeezed in
                # before the window: the single sign-on wants a person, and it
                # blocks for as long as that takes -- longer than a whole round.
                left = (deadline - self.server_clock.now()).total_seconds()
                await self.session.refresh(
                    client,
                    may_reauthenticate=left > self.session.reauthentication_seconds,
                )
        finally:
            self.idle_until = None
