from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

import pytest
from ruccourse import window as window_module
from ruccourse.clock import ServerClock
from ruccourse.settings import CourseSettings
from ruccourse.window import RoundWindow


def _window(**overrides: Any) -> RoundWindow:
    return RoundWindow(CourseSettings(**overrides), ServerClock())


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
    monkeypatch: pytest.MonkeyPatch,
    minute: int,
    second: int,
    expected: float,
) -> None:
    window = _window(round_interval_minutes=5)
    frozen = datetime(2026, 7, 27, 15, minute, second)
    monkeypatch.setattr(window.clock, "now", lambda: frozen)

    assert window.wait_seconds() == pytest.approx(expected)
    assert window.is_open() is (expected == 0.0)


def test_the_window_follows_the_server_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Seats are released on the server's clock; ours only has to agree."""
    window = _window(round_interval_minutes=5)
    local = datetime(2026, 7, 27, 15, 0, 20)
    # The server is 10s behind us, so it is still inside the window.
    monkeypatch.setattr(window.clock, "now", lambda: local)
    assert window.is_open() is False
    monkeypatch.setattr(
        window.clock, "now", lambda: local.replace(second=local.second - 10)
    )
    assert window.is_open() is True


def _fake_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[[], float]:
    """Drive the window off a clock that only moves when something sleeps."""
    state = {"now": 0.0}

    def now() -> float:
        return state["now"]

    async def sleep(delay: float) -> None:
        state["now"] += delay

    monkeypatch.setattr(window_module, "timer", now)
    monkeypatch.setattr(asyncio, "sleep", sleep)

    def advance(seconds: float) -> None:
        state["now"] += seconds

    now.advance = advance  # pyright: ignore[reportFunctionMemberAccess]
    return now


def _costing(
    clock: Callable[[], float], seconds: float
) -> Callable[[], Awaitable[None]]:
    async def action() -> None:
        clock.advance(seconds)  # pyright: ignore[reportFunctionMemberAccess]

    return action


async def test_idle_ends_on_time_when_session_checks_are_slow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A session check is a network round trip; it must come out of the budget.

    Charging only the sleep to the countdown overshot the window by a third,
    which slept through the start of the round and sent nothing at all.
    """
    window = _window(
        cookies_check_interval_seconds=10, cookies_check_timeout_seconds=10
    )
    clock = _fake_clock(monkeypatch)
    refreshes = 0

    async def refresh() -> None:
        nonlocal refreshes
        refreshes += 1
        clock.advance(3.5)  # pyright: ignore[reportFunctionMemberAccess]

    await window.idle(223, refresh=refresh, warm_up=_noop)

    assert refreshes > 0
    assert 223 <= clock() <= 224
    assert window.idle_until is None


async def test_idle_never_starts_a_check_it_cannot_finish(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A check runs until its own timeout, so the tail of the window is reserved."""
    window = _window(
        cookies_check_interval_seconds=10,
        cookies_check_timeout_seconds=10,
        connection_warmup_seconds=0,
    )
    clock = _fake_clock(monkeypatch)

    await window.idle(223, refresh=_costing(clock, 10.0), warm_up=_noop)

    assert 223 <= clock() <= 224


async def test_idle_warms_the_pool_just_before_the_window_opens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cold pool costs a full handshake on the first requests of the round."""
    window = _window(
        cookies_check_interval_seconds=10,
        cookies_check_timeout_seconds=10,
        connection_warmup_seconds=5,
    )
    clock = _fake_clock(monkeypatch)
    warmed_at: list[float] = []

    async def warm_up() -> None:
        warmed_at.append(clock())
        clock.advance(3.0)  # pyright: ignore[reportFunctionMemberAccess]

    await window.idle(223, refresh=_costing(clock, 1.0), warm_up=warm_up)

    assert len(warmed_at) == 1
    # Late enough that the connections are still open when the round starts.
    assert 218 <= warmed_at[0] <= 223
    assert 223 <= clock() <= 224


async def test_idle_without_warmup_still_lands_on_the_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _window(connection_warmup_seconds=0)
    clock = _fake_clock(monkeypatch)
    warmups = 0

    async def warm_up() -> None:
        nonlocal warmups
        warmups += 1

    await window.idle(30, refresh=_costing(clock, 1.0), warm_up=warm_up)

    assert warmups == 0
    assert 30 <= clock() <= 31


def test_schedule_describes_the_rhythm() -> None:
    assert _window(round_interval_minutes=5).schedule() == (
        "every 5min, 31s per round, opening 15s before the mark"
    )
