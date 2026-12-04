from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import pytest
from fake_clock import FakeClock  # type: ignore[import-untyped]

from rucourse.clock import ServerClock
from rucourse.window import Phase, RoundWindow


def _window(second_past_mark: float) -> tuple[RoundWindow, FakeClock, ServerClock]:
    at = datetime(2026, 7, 27, 15, 0, 0) + timedelta(seconds=second_past_mark)
    clock = FakeClock(at)
    server_clock = ServerClock(clock)
    return RoundWindow(5, server_clock), clock, server_clock


@pytest.mark.parametrize(
    ("second_past_mark", "wait"),
    [(-3.5, 0.5), (-3, 0), (0, 0), (6.9, 0), (7, 290), (150, 147)],
)
def test_the_window_is_the_seconds_around_the_mark(
    second_past_mark: float, wait: float
) -> None:
    window, _clock, _server = _window(second_past_mark)
    assert window.wait_seconds() == pytest.approx(wait)
    assert window.phase() is (Phase.INTERLUDE if wait else Phase.SENDING)


@pytest.mark.parametrize(
    ("second_past_mark", "minute"), [(-3, 0), (6, 0), (7, 5), (290, 5)]
)
def test_the_mark_is_the_release_the_window_is_aimed_at(
    second_past_mark: float, minute: int
) -> None:
    window, _clock, _server = _window(second_past_mark)
    assert window.mark() == datetime(2026, 7, 27, 15, minute, 0)


def test_the_window_follows_the_server_clock() -> None:
    """Seats are released on the server's clock; ours only has to agree."""
    window, clock, server_clock = _window(10)
    assert window.phase() is Phase.INTERLUDE

    # Taught the way a run learns it: from a `Date` header, eight seconds behind.
    local = clock.now()
    header = format_datetime(
        (local - timedelta(seconds=8)).astimezone(UTC), usegmt=True
    )
    at = local.timestamp()
    server_clock.observe(header, sent_at=at, received_at=at)

    assert window.phase() is Phase.SENDING
