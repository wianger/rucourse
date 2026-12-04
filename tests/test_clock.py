from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fake_clock import FakeClock  # type: ignore[import-untyped]

from rucourse.clock import ServerClock, SystemClock

# 2026-07-27 08:00:00 UTC, in the format a Date header uses.
DATE_HEADER = "Mon, 27 Jul 2026 08:00:00 GMT"
DATE_EPOCH = datetime(2026, 7, 27, 8, 0, 0, tzinfo=UTC).timestamp()


def test_offset_is_zero_before_anything_is_observed() -> None:
    assert ServerClock().offset == 0.0


def test_offset_measures_a_local_clock_running_ahead() -> None:
    """The window is aimed at a second on the server's clock, not on ours."""
    clock = ServerClock()
    # Local clock reads two seconds later than the server's, round trip 0.2s.
    clock.observe(DATE_HEADER, sent_at=DATE_EPOCH + 2.4, received_at=DATE_EPOCH + 2.6)

    # Date is truncated to the second, so the server instant is taken as +0.5.
    assert clock.offset == -2.0
    assert clock.samples == 1


def test_offset_ignores_a_single_slow_response() -> None:
    clock = ServerClock()
    for _ in range(4):
        clock.observe(DATE_HEADER, sent_at=DATE_EPOCH, received_at=DATE_EPOCH + 1.0)
    # One request that queued behind the server for ten seconds.
    clock.observe(DATE_HEADER, sent_at=DATE_EPOCH, received_at=DATE_EPOCH + 20.0)

    assert clock.offset == 0.0


def test_offset_survives_a_missing_or_unparseable_header() -> None:
    clock = ServerClock()
    clock.observe(None, sent_at=0.0, received_at=1.0)
    clock.observe("not a date", sent_at=0.0, received_at=1.0)
    assert clock.samples == 0
    assert clock.offset == 0.0


def test_now_applies_the_offset() -> None:
    clock = ServerClock()
    clock.observe(DATE_HEADER, sent_at=DATE_EPOCH + 9.5, received_at=DATE_EPOCH + 10.5)
    drift = (clock.now() - datetime.now()).total_seconds()
    assert drift == pytest.approx(-9.5, abs=0.05)


def test_the_system_clock_reads_this_machine() -> None:
    clock = SystemClock()
    before = datetime.now()

    now = clock.now()

    assert before <= now <= datetime.now()
    assert clock.monotonic() > 0


async def test_the_system_clock_really_waits() -> None:
    clock = SystemClock()
    started = clock.monotonic()

    await clock.sleep(0.01)

    assert clock.monotonic() - started >= 0.01


def test_the_server_clock_reads_local_time_through_its_clock() -> None:
    """Server time is local time plus an offset, so the local half is injected.

    Without this, a simulated run would aim its rounds at the real calendar
    while everything else in it lived in simulated time.
    """
    clock = FakeClock(datetime(2026, 9, 10, 12, 0, 0))
    server_clock = ServerClock(clock)

    assert server_clock.now() == clock.now()
    assert server_clock.local_time() == pytest.approx(clock.now().timestamp())

    clock.advance(90)

    assert server_clock.now() == clock.now()
