"""The stretch between two Windows."""

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from typing import Any, cast

import pytest
from fake_clock import FakeClock

from rucourse.clock import ServerClock
from rucourse.interlude import Interlude
from rucourse.window import RoundWindow

MARK = datetime(2026, 9, 10, 12, 0, 0)


class CountingSession:
    """A session check that costs a round trip, as a real one does."""

    def __init__(self, clock: FakeClock, seconds: float) -> None:
        self.clock = clock
        self.seconds = seconds
        self.checks = 0

    async def check(self, _client: object) -> None:
        self.checks += 1
        await self.clock.sleep(self.seconds)


def _interlude(
    past_mark: float, *, check_seconds: float = 1.0
) -> tuple[Interlude, FakeClock, CountingSession]:
    clock = FakeClock(MARK + timedelta(seconds=past_mark))
    server_clock = ServerClock(clock)
    session = CountingSession(clock, check_seconds)
    interlude = Interlude(
        window=RoundWindow(5, server_clock),
        clock=clock,
        session=cast(Any, session),
    )
    return interlude, clock, session


@pytest.mark.parametrize(
    ("past_mark", "checks"),
    [
        (0, 0),  # the window is open: nothing to wait out
        (7, 1),
        # 30s of timeout and 60s of sign-in would not fit before the window.
        (220, 0),
    ],
)
async def test_a_wait_ends_as_the_window_opens(past_mark: float, checks: int) -> None:
    """However long the one check takes: charging only the sleep to the wait
    once slept through the start of the round."""
    interlude, clock, session = _interlude(past_mark, check_seconds=20)
    await clock.run(interlude.wait(cast(Any, None)))
    assert session.checks == checks
    assert interlude.window.wait_seconds() == 0
    assert clock.elapsed == (0 if past_mark == 0 else 297 - past_mark)


async def test_a_wait_never_outlasts_the_stop_time() -> None:
    interlude, clock, _session = _interlude(60)
    stop_time = clock.now() + timedelta(seconds=20)
    await clock.run(interlude.wait(cast(Any, None), stop_time=stop_time))
    assert clock.now() == stop_time


async def test_a_hold_ends_as_the_first_window_opens() -> None:
    """`--from 14:00` aims the first Round at the 14:00 mark, with a session
    checked just before it: hours of holding outlast any session."""
    interlude, clock, session = _interlude(60, check_seconds=20)
    await clock.run(interlude.hold(cast(Any, None), MARK + timedelta(hours=2)))
    assert clock.now() == MARK + timedelta(hours=2, seconds=-3)
    assert interlude.holding_for is None
    assert session.checks == 1


async def test_a_hold_ends_early_enough_for_a_server_that_runs_ahead() -> None:
    """Fifteen seconds ahead, the server opens the 14:00 Window at 13:59:42
    here; ending the hold at 13:59:57 would miss the Round entirely."""
    interlude, clock, _session = _interlude(60)
    server_clock = interlude.window.server_clock
    local = server_clock.local_time()
    date = format_datetime(datetime.fromtimestamp(local + 15, UTC), usegmt=True)
    server_clock.observe(date, sent_at=local + 0.5, received_at=local + 0.5)
    await clock.run(interlude.hold(cast(Any, None), MARK + timedelta(hours=2)))
    assert clock.now() == MARK + timedelta(hours=2, seconds=-18)
    assert interlude.window.wait_seconds() == 0


async def test_a_hold_never_outlasts_the_stop_time() -> None:
    interlude, clock, _session = _interlude(60)
    stop_time = clock.now() + timedelta(minutes=10)
    await clock.run(
        interlude.hold(cast(Any, None), MARK + timedelta(hours=5), stop_time=stop_time)
    )
    assert clock.now() == stop_time


async def test_a_start_time_already_here_holds_nothing() -> None:
    interlude, clock, _session = _interlude(60)
    await clock.run(interlude.hold(cast(Any, None), MARK))
    assert clock.elapsed == 0
