from __future__ import annotations

import asyncio
from typing import Any, cast

from ruccourse.client import CourseClient
from ruccourse.course import Course
from ruccourse.outcome import SelectionResult, classify_result
from ruccourse.pacing import RateLimiter
from ruccourse.round import CourseSelector, Round
from ruccourse.settings import CourseSettings
from ruccourse.window import Phase


def _courses(count: int) -> list[Course]:
    return [
        Course.from_payload({"ktmc_name": f"course-{index}"}, index)
        for index in range(count)
    ]


class SlowClient:
    """Answers only when released, so a test can hold requests in flight."""

    def __init__(self, code: str = "eywxt.save.stuLimit.error") -> None:
        self.code = code
        self.sent: list[str] = []
        self.finished: list[str] = []
        self.gate = asyncio.Event()
        self.gate.set()

    async def select(self, name: str, _payload: dict[str, Any]) -> SelectionResult:
        self.sent.append(name)
        await self.gate.wait()
        self.finished.append(name)
        return classify_result(name, {"errorCode": self.code})


def _round(
    client: object,
    *,
    phase: Any,
    on_result: Any = None,
    **overrides: Any,
) -> Round:
    def ignore(*_args: object) -> None:
        """Result handling belongs to the runner; a Round only sends."""

    settings = CourseSettings(
        requests_per_second=1000, request_speed_hard_limit=1000, **overrides
    )
    return Round(
        client=cast(CourseClient, client),
        settings=settings,
        limiter=RateLimiter(settings.requests_per_second),
        selector=CourseSelector(settings.priority_weight),
        phase=phase,
        on_result=on_result or ignore,
    )


async def test_a_round_stops_when_the_window_closes() -> None:
    client = SlowClient()
    phases = iter([Phase.SHOULDER] * 3 + [Phase.INTERLUDE] * 100)
    round_ = _round(client, phase=lambda: next(phases))

    await round_.run(_courses(2))

    # Three reads say open, then it is closed; a launch costs three reads.
    assert len(client.sent) == 1


async def test_a_round_stops_at_the_deadline_even_with_the_window_open() -> None:
    client = SlowClient()
    round_ = _round(client, phase=lambda: Phase.FINISHED)

    await round_.run(_courses(2))

    assert client.sent == []


async def test_a_round_waits_for_what_it_launched_before_returning() -> None:
    """The runner reads the wait to the next round the moment this returns.

    If requests were still in flight, that figure would be read too early and
    the idle would sleep straight through the round it was meant to catch.
    """
    client = SlowClient()
    client.gate.clear()
    # The phase is asked at the top of the loop, when sizing the in-flight
    # cap, and again after the pacer: three reads per launch.
    phases = iter([Phase.SHOULDER] * 3 + [Phase.INTERLUDE] * 100)
    round_ = _round(client, phase=lambda: next(phases))

    task = asyncio.create_task(round_.run(_courses(1)))
    for _ in range(10):
        await asyncio.sleep(0)
    assert client.sent, "the round launched nothing"
    assert not client.finished, "nothing was held in flight"

    client.gate.set()
    await asyncio.wait_for(task, timeout=1)

    assert len(client.finished) == len(client.sent)


async def test_a_round_never_exceeds_the_in_flight_cap() -> None:
    client = SlowClient()
    client.gate.clear()
    round_ = _round(client, phase=lambda: Phase.SHOULDER, max_concurrent_requests=3)

    task = asyncio.create_task(round_.run(_courses(5)))
    await asyncio.sleep(0.05)
    in_flight = len(client.sent) - len(client.finished)
    client.gate.set()
    task.cancel()

    assert in_flight <= 3


def test_rotation_stays_fair_when_a_course_is_removed() -> None:
    """A rotating index skips a course whenever the list shrinks under it."""
    selector = CourseSelector(1.0)
    courses = _courses(3)

    for _ in range(3):
        selector.next_course(courses)
    courses.remove(courses[0])
    picked = [selector.next_course(courses).name for _ in range(4)]

    assert picked == ["course-1", "course-2", "course-1", "course-2"]


def test_priority_weight_favours_the_top_of_the_list() -> None:
    """Multiplying instead of dividing gave the bottom of the list more requests.

    Invisible at the default weight of 1, which is why it shipped.
    """
    selector = CourseSelector(0.5)
    courses = _courses(2)

    picked = [selector.next_course(courses).name for _ in range(60)]

    assert picked.count("course-0") == 2 * picked.count("course-1")


def test_priority_weight_of_one_shares_requests_equally() -> None:
    selector = CourseSelector(1.0)
    courses = _courses(2)

    picked = [selector.next_course(courses).name for _ in range(60)]

    assert picked.count("course-0") == picked.count("course-1")


def test_launch_counts_survive_across_rounds() -> None:
    """Per-round counters would hand the top choice its full share again every
    round, undoing the weighting the moment a round ended."""
    selector = CourseSelector(1.0)
    courses = _courses(2)

    selector.next_course(courses)
    assert selector.launched(courses[0]) == 1
    selector.next_course(courses)

    assert [selector.launched(course) for course in courses] == [1, 1]
