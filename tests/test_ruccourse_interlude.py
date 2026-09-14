"""The stretch between two Windows.

These used to live beside the window geometry, which is why they are worth
keeping together now: every one of them is a bug this tool has shipped, and all
four are about the same thing -- something that had to finish before the round
opened, and did not.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, cast

import pytest
from ruccourse.client import CourseClient
from ruccourse.clock import FakeClock, ServerClock
from ruccourse.interlude import Interlude
from ruccourse.settings import CourseSettings
from ruccourse.window import RoundWindow


class CountingClient:
    """A client whose warm-up costs whatever the test says it costs."""

    def __init__(self, clock: FakeClock, *, seconds: float = 0.0) -> None:
        self.clock = clock
        self.seconds = seconds
        self.warmed_at: list[float] = []

    async def warm_up(self) -> int:
        self.warmed_at.append(self.clock.elapsed)
        self.clock.advance(self.seconds)
        return 8

    def update_cookies(self, cookies: dict[str, str]) -> None:
        del cookies


class CountingSession:
    """A session check that costs a round trip, as a real one does."""

    def __init__(self, clock: FakeClock, *, seconds: float = 0.0) -> None:
        self.clock = clock
        self.seconds = seconds
        self.checked_at: list[float] = []

    @property
    def reauthentication_seconds(self) -> float:
        return 60.0

    async def check(self, _client: object) -> None:
        self.checked_at.append(self.clock.elapsed)
        self.clock.advance(self.seconds)


# A round mark, so the window is open. One minute past it, so it is not.
ON_A_MARK = datetime(2026, 9, 10, 12, 0, 0)
BETWEEN_ROUNDS = datetime(2026, 9, 10, 12, 1, 0)


def _interlude(
    *,
    check_seconds: float = 0.0,
    warm_seconds: float = 0.0,
    start: datetime = ON_A_MARK,
    **overrides: Any,
) -> tuple[Interlude, FakeClock, CountingClient, CountingSession]:
    clock = FakeClock(start)
    settings = CourseSettings(**overrides)
    server_clock = ServerClock(clock)
    client = CountingClient(clock, seconds=warm_seconds)
    session = CountingSession(clock, seconds=check_seconds)
    interlude = Interlude(
        settings=settings,
        window=RoundWindow(settings, server_clock, clock),
        clock=clock,
        server_clock=server_clock,
        session=cast(Any, session),
    )
    return interlude, clock, client, session


async def _count_down(
    interlude: Interlude,
    clock: FakeClock,
    client: CountingClient,
    seconds: float,
    *,
    warming: bool = True,
) -> None:
    await clock.run(
        interlude._count_down(  # pyright: ignore[reportPrivateUsage]
            seconds, cast(CourseClient, client), warming=warming
        )
    )


async def test_it_ends_on_time_when_session_checks_are_slow() -> None:
    """A session check is a network round trip; it must come out of the budget.

    Charging only the sleep to the countdown overshot the window by a third,
    which slept through the start of the round and sent nothing at all.
    """
    interlude, clock, client, session = _interlude(
        check_seconds=3.5,
        session_check_timeout_seconds=10,
    )

    await _count_down(interlude, clock, client, 223)

    assert session.checked_at == [0.0]
    assert 223 <= clock.elapsed <= 224
    assert interlude.idle_until is None
    assert interlude.waiting is False


async def test_no_check_is_started_that_cannot_finish() -> None:
    """A check runs until its own timeout, so the tail of the wait is reserved."""
    interlude, clock, client, _session = _interlude(
        check_seconds=10.0,
        session_check_timeout_seconds=10,
        connection_warmup_seconds=0,
    )

    await _count_down(interlude, clock, client, 223)

    assert 223 <= clock.elapsed <= 224


async def test_the_one_check_comes_first_where_there_is_the_most_room() -> None:
    """One check per Interlude, at its start, and never one that could not be
    acted on: a check is only worth making where the sign-in it might call
    for would also fit before the Window. See ADR-0005."""
    interlude, clock, client, session = _interlude(
        session_check_timeout_seconds=30,
        connection_warmup_seconds=8,
    )

    await _count_down(interlude, clock, client, 268)

    assert session.checked_at == [0.0]

    # 30s timeout + 60s sign-in + 8s warm-up: a wait of 90s has no room.
    interlude, clock, client, session = _interlude(
        session_check_timeout_seconds=30,
        connection_warmup_seconds=8,
        start=BETWEEN_ROUNDS,
    )

    await _count_down(interlude, clock, client, 90)

    assert session.checked_at == []
    assert 90 <= clock.elapsed <= 91


async def test_the_pool_is_warmed_just_before_the_window_opens() -> None:
    """A cold pool costs a full handshake on the first requests of the round."""
    interlude, clock, client, _session = _interlude(
        check_seconds=1.0,
        warm_seconds=3.0,
        session_check_timeout_seconds=10,
        connection_warmup_seconds=5,
    )

    await _count_down(interlude, clock, client, 223)

    assert len(client.warmed_at) == 1
    # Late enough that the connections are still open when the round starts.
    assert 218 <= client.warmed_at[0] <= 223
    assert 223 <= clock.elapsed <= 224


async def test_without_warmup_it_still_lands_on_the_deadline() -> None:
    interlude, clock, client, _session = _interlude(
        check_seconds=1.0, connection_warmup_seconds=0
    )

    await _count_down(interlude, clock, client, 30)

    assert client.warmed_at == []
    assert 30 <= clock.elapsed <= 31


async def test_a_wait_the_stop_time_cut_short_warms_nothing() -> None:
    """There is no round coming to warm a pool for, only the end of the run."""
    interlude, clock, client, _session = _interlude(
        connection_warmup_seconds=8, start=BETWEEN_ROUNDS
    )

    await clock.run(
        interlude.wait(
            cast(CourseClient, client),
            stop_time=clock.now() + timedelta(seconds=20),
        )
    )

    assert client.warmed_at == []
    assert 20 <= clock.elapsed <= 21


async def test_an_open_window_is_not_waited_out() -> None:
    interlude, clock, client, _session = _interlude()
    # FakeClock starts on a round mark, so the window is already open.
    assert interlude.window.is_open() is True

    await clock.run(interlude.wait(cast(CourseClient, client)))

    assert clock.elapsed == 0.0


async def test_it_announces_when_the_next_round_opens(
    caplog: pytest.LogCaptureFixture,
) -> None:
    interlude, clock, client, _session = _interlude(connection_warmup_seconds=0)

    with caplog.at_level("INFO", logger="ruccourse"):
        await _count_down(interlude, clock, client, 45)

    assert "Idle for 45s" in caplog.text


async def test_a_wait_too_short_for_a_warm_up_does_not_start_one() -> None:
    """It could not finish before the window opens, so it would only delay it.

    The pool it would be opening is still open anyway: a wait this short means
    the last round was moments ago.
    """
    interlude, clock, client, _session = _interlude(
        warm_seconds=3.0, connection_warmup_seconds=8, start=BETWEEN_ROUNDS
    )

    await _count_down(interlude, clock, client, 3)

    assert client.warmed_at == []
    assert 3 <= clock.elapsed <= 4


async def test_a_hold_ends_a_lead_and_a_warm_up_before_the_start_time() -> None:
    """`--from 09:00` aims the first Round at the 09:00 mark, so the ordinary
    wait must still have room to warm the pool and open the Window for it."""
    interlude, clock, _client, session = _interlude(
        start=BETWEEN_ROUNDS,
        round_lead_seconds=15,
        connection_warmup_seconds=8.0,
    )
    start_time = BETWEEN_ROUNDS + timedelta(hours=2)

    assert interlude.holding is False
    await clock.run(interlude.hold(start_time))

    assert clock.now() == start_time - timedelta(seconds=23)
    assert interlude.holding is False
    assert session.checked_at == []


async def test_a_hold_never_outlasts_the_stop_time() -> None:
    interlude, clock, _client, _session = _interlude(start=BETWEEN_ROUNDS)
    stop_time = BETWEEN_ROUNDS + timedelta(minutes=10)

    await clock.run(
        interlude.hold(BETWEEN_ROUNDS + timedelta(hours=5), stop_time=stop_time)
    )

    assert clock.now() == stop_time


async def test_a_start_time_already_here_holds_nothing() -> None:
    interlude, clock, _client, _session = _interlude(start=BETWEEN_ROUNDS)
    await clock.run(interlude.hold(BETWEEN_ROUNDS - timedelta(minutes=1)))
    assert clock.now() == BETWEEN_ROUNDS
