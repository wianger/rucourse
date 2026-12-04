from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, cast

from rucourse.client import CourseClient
from rucourse.course import Course
from rucourse.outcome import Reply, read_reply
from rucourse.pacing import RateLimiter
from rucourse.round import Round
from rucourse.window import Phase


def _courses(count: int) -> list[Course]:
    return [
        Course.from_payload({"ktmc_name": f"course-{index}"}, index)
        for index in range(count)
    ]


class SlowClient:
    """Answers only when released, so a test can hold requests in flight."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.finished: list[str] = []
        self.gate = asyncio.Event()

    async def select(self, name: str, _payload: dict[str, Any]) -> Reply:
        self.sent.append(name)
        await self.gate.wait()
        self.finished.append(name)
        return read_reply(name, {"errorCode": "eywxt.save.stuLimit.error"})


def _ignore(_reply: Reply, _course: Course, _courses: list[Course]) -> None:
    """What a reply means is the runner's to say; a Round only sends."""


def _round(client: SlowClient, phase: Callable[[], Phase]) -> Round:
    return Round(
        client=cast(CourseClient, client),
        limiter=RateLimiter(1000),
        phase=phase,
        on_reply=_ignore,
    )


def _open_for(launches: int) -> Callable[[], Phase]:
    """The phase is read twice per launch: before and after the pacer."""
    phases = iter([Phase.SENDING] * (2 * launches) + [Phase.INTERLUDE] * 100)
    return lambda: next(phases)


async def test_a_round_stops_when_the_window_closes() -> None:
    client = SlowClient()
    client.gate.set()
    await _round(client, _open_for(3)).run(_courses(2))
    assert len(client.sent) == 3


async def test_a_round_stops_when_the_run_is_over() -> None:
    client = SlowClient()
    await _round(client, lambda: Phase.FINISHED).run(_courses(2))
    assert client.sent == []


async def test_a_round_waits_for_what_it_launched() -> None:
    """The wait for the next round is read the moment this returns. And a slow
    server delays nothing: every request goes out before the first answer."""
    client = SlowClient()
    task = asyncio.create_task(_round(client, _open_for(20)).run(_courses(1)))
    await asyncio.sleep(0.1)
    assert len(client.sent) == 20
    assert not client.finished
    assert not task.done()

    client.gate.set()
    await asyncio.wait_for(task, timeout=1)
    assert len(client.finished) == 20


async def test_requests_are_shared_equally_when_a_course_is_removed() -> None:
    """A rotating index skips a course whenever the list shrinks under it."""
    client = SlowClient()
    client.gate.set()
    courses = _courses(3)
    phase = _open_for(7)
    round_ = _round(client, phase)

    def remove_one(_reply: Reply, course: Course, courses: list[Course]) -> None:
        if course.position == 0 and course in courses:
            courses.remove(course)

    round_.on_reply = remove_one
    await round_.run(courses)

    assert client.sent.count("course-1") == client.sent.count("course-2") == 3
