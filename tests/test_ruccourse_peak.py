"""The Peak: the few seconds around the mark where a seat can be won."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from ruccourse.client import CourseClient
from ruccourse.clock import ServerClock
from ruccourse.pacing import RateLimiter
from ruccourse.paths import CoursePaths
from ruccourse.round import CourseSelector, Round
from ruccourse.settings import PEAK_LEAD_SECONDS, CourseSettings
from ruccourse.simulation import (
    FakeClock,
    plausible_system,
    run_simulation,
    simulated_courses,
)
from ruccourse.window import RoundWindow
from test_ruccourse_round import SlowClient, _courses  # type: ignore[import-untyped]

AT_THE_MARK = datetime(2026, 9, 11, 13, 0, 0)


@pytest.mark.parametrize(
    ("seconds_past_mark", "expected"),
    [
        (-14.0, False),
        (-2.1, False),
        (-2.0, True),
        (0.0, True),
        (3.9, True),
        (4.0, False),
        (15.0, False),
    ],
)
def test_the_peak_starts_just_before_the_mark(
    seconds_past_mark: float, expected: bool
) -> None:
    settings = CourseSettings(peak_seconds=6)
    clock = FakeClock(AT_THE_MARK + timedelta(seconds=seconds_past_mark))
    window = RoundWindow(settings, ServerClock(clock), clock)

    assert window.in_peak() is expected
    assert PEAK_LEAD_SECONDS == 2


def test_the_peak_cap_is_what_the_peak_can_launch() -> None:
    settings = CourseSettings(peak_seconds=6, peak_requests_per_second=10)
    assert settings.peak_inflight_cap == 60
    # Never below the ordinary cap: a Peak must not be *slower*.
    assert CourseSettings(peak_seconds=0).peak_inflight_cap == 8


def test_a_peak_cannot_outrun_the_hard_limit_or_the_window() -> None:
    with pytest.raises(ValueError, match="exceeds request_speed_hard_limit"):
        CourseSettings(peak_requests_per_second=11)
    with pytest.raises(ValueError, match="does not fit in the window"):
        CourseSettings(round_lead_seconds=1)
    with pytest.raises(ValueError, match="does not fit in the window"):
        CourseSettings(peak_seconds=30)


async def _in_flight_under(*, peak: bool) -> int:
    settings = CourseSettings(
        requests_per_second=1000,
        request_speed_hard_limit=1000,
        peak_requests_per_second=1000,
        max_concurrent_requests=3,
        peak_seconds=1,
    )
    client = SlowClient()
    client.gate.clear()
    round_ = Round(
        client=cast(CourseClient, client),
        settings=settings,
        limiter=RateLimiter(settings.requests_per_second),
        selector=CourseSelector(1.0),
        is_open=lambda: True,
        is_finished=lambda: False,
        on_result=lambda *_args: None,  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
        in_peak=lambda: peak,
    )
    task = asyncio.create_task(round_.run(_courses(5)))
    await asyncio.sleep(0.05)
    in_flight = len(client.sent) - len(client.finished)
    client.gate.set()
    task.cancel()
    return in_flight


async def test_the_peak_lifts_the_in_flight_cap() -> None:
    """Eight slots over a 3.6s reply is 2.2 req/s whatever the rate says."""
    assert await _in_flight_under(peak=False) <= 3
    assert await _in_flight_under(peak=True) > 3


async def test_a_rehearsal_wins_its_seat_in_the_peak(tmp_path: Path) -> None:
    settings = CourseSettings(silent=True)
    clock = FakeClock(datetime(2026, 9, 11, 22, 0, 0))
    courses = simulated_courses(["wanted", "other"])

    report = await run_simulation(
        paths=CoursePaths.create(tmp_path),
        settings=settings,
        courses=courses,
        clock=clock,
        system=plausible_system(clock, courses, settings=settings),
        for_seconds=2 * settings.round_interval_minutes * 60,
    )

    assert report.record_file is not None
    lines: list[dict[str, Any]] = [
        json.loads(line) for line in report.record_file.read_text().splitlines()
    ]
    rounds = [line for line in lines if line["kind"] == "round"]
    win = next(line for line in lines if line.get("outcome") == "selected")
    # Released on the mark, answered within the Peak.
    assert 0 <= win["seconds_in"] <= settings.peak_seconds - PEAK_LEAD_SECONDS
    winning_round = next(line for line in rounds if line["index"] == win["round"])
    assert winning_round["peak_sent"] > 0
