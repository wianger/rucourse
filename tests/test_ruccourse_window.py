from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from typing import Any

import pytest
from ruccourse.clock import ServerClock
from ruccourse.settings import CourseSettings
from ruccourse.simulation import FakeClock
from ruccourse.window import RoundWindow

# A whole second, so the truncation midpoint the server clock applies to a
# `Date` header is the only fraction in play.
AT_THE_MARK = datetime(2026, 7, 27, 15, 0, 0)


def _window(
    clock: FakeClock | None = None,
    **overrides: Any,
) -> tuple[RoundWindow, FakeClock, ServerClock]:
    clock = clock or FakeClock()
    server_clock = ServerClock(clock)
    window = RoundWindow(CourseSettings(**overrides), server_clock, clock)
    return window, clock, server_clock


def _skew(clock: FakeClock, server_clock: ServerClock, seconds: float) -> None:
    """Teach the server clock an offset the way a run does: from a `Date`.

    Reaching in and setting the offset would prove nothing -- the header is the
    only route by which a real run ever learns the server disagrees with us.
    """
    local = clock.now()
    header = format_datetime(
        (local + timedelta(seconds=seconds)).astimezone(UTC), usegmt=True
    )
    at = local.timestamp()
    server_clock.observe(header, sent_at=at, received_at=at)


async def _noop() -> None:
    return None


@pytest.mark.parametrize(
    ("minute", "second", "expected"),
    [
        # The window opens 15s before every 5-minute mark and lasts 31s, so it
        # runs from :45 of minute 4 through :15 of minute 0.
        (4, 45, 0.0),
        (4, 59, 0.0),
        (0, 0, 0.0),
        (0, 15, 0.0),
        (0, 16, 269.0),
        # 2:30 to the next opening at 4:45.
        (2, 30, 135.0),
        (4, 44, 1.0),
    ],
)
def test_wait_seconds_tracks_the_sending_window(
    minute: int,
    second: int,
    expected: float,
) -> None:
    clock = FakeClock(datetime(2026, 7, 27, 15, minute, second))
    window, _clock, _server = _window(clock, round_interval_minutes=5)

    assert window.wait_seconds() == pytest.approx(expected)
    assert window.is_open() is (expected == 0.0)


def test_the_window_follows_the_server_clock() -> None:
    """Seats are released on the server's clock; ours only has to agree."""
    clock = FakeClock(AT_THE_MARK.replace(second=20))
    window, _clock, server_clock = _window(clock, round_interval_minutes=5)

    # Our clock says :20, past the close at :15.
    assert window.is_open() is False

    # The server says it is ten seconds earlier, and the server is the one
    # releasing seats -- so the window is still open after all.
    _skew(clock, server_clock, -10)
    assert server_clock.offset == pytest.approx(-9.5)
    assert window.is_open() is True


def _costing(clock: FakeClock, seconds: float) -> Callable[[], Awaitable[None]]:
    async def action() -> None:
        clock.advance(seconds)

    return action


async def test_idle_ends_on_time_when_session_checks_are_slow() -> None:
    """A session check is a network round trip; it must come out of the budget.

    Charging only the sleep to the countdown overshot the window by a third,
    which slept through the start of the round and sent nothing at all.
    """
    window, clock, _server = _window(
        cookies_check_interval_seconds=10, cookies_check_timeout_seconds=10
    )
    refreshes = 0

    async def refresh() -> None:
        nonlocal refreshes
        refreshes += 1
        clock.advance(3.5)

    await clock.run(window.idle(223, refresh=refresh, warm_up=_noop))

    assert refreshes > 0
    assert 223 <= clock.elapsed <= 224
    assert window.idle_until is None


async def test_idle_never_starts_a_check_it_cannot_finish() -> None:
    """A check runs until its own timeout, so the tail of the window is reserved."""
    window, clock, _server = _window(
        cookies_check_interval_seconds=10,
        cookies_check_timeout_seconds=10,
        connection_warmup_seconds=0,
    )

    await clock.run(window.idle(223, refresh=_costing(clock, 10.0), warm_up=_noop))

    assert 223 <= clock.elapsed <= 224


async def test_idle_warms_the_pool_just_before_the_window_opens() -> None:
    """A cold pool costs a full handshake on the first requests of the round."""
    window, clock, _server = _window(
        cookies_check_interval_seconds=10,
        cookies_check_timeout_seconds=10,
        connection_warmup_seconds=5,
    )
    warmed_at: list[float] = []

    async def warm_up() -> None:
        warmed_at.append(clock.elapsed)
        clock.advance(3.0)

    await clock.run(window.idle(223, refresh=_costing(clock, 1.0), warm_up=warm_up))

    assert len(warmed_at) == 1
    # Late enough that the connections are still open when the round starts.
    assert 218 <= warmed_at[0] <= 223
    assert 223 <= clock.elapsed <= 224


async def test_idle_without_warmup_still_lands_on_the_deadline() -> None:
    window, clock, _server = _window(connection_warmup_seconds=0)
    warmups = 0

    async def warm_up() -> None:
        nonlocal warmups
        warmups += 1

    await clock.run(window.idle(30, refresh=_costing(clock, 1.0), warm_up=warm_up))

    assert warmups == 0
    assert 30 <= clock.elapsed <= 31


def test_next_open_is_local_time() -> None:
    """The next opening is shown on this machine's clock, not the server's."""
    clock = FakeClock(AT_THE_MARK.replace(minute=2, second=30))
    window, _clock, server_clock = _window(clock, round_interval_minutes=5)
    _skew(clock, server_clock, 30)

    # 135s to the opening on the server's clock, counted from *our* now.
    assert window.next_open() == clock.now() + timedelta(seconds=window.wait_seconds())


def test_schedule_describes_the_rhythm() -> None:
    window, _clock, _server = _window(round_interval_minutes=5)
    assert window.schedule() == (
        "every 5min, 31s per round, opening 15s before the mark"
    )
