"""Drive a whole run through its one interface, `CourseRunner.run()`.

Every test of the runner used to call `_request_loop` with a course list in
hand; this writes the list where a run reads it and hands the run its stub
client and session at construction, so nothing reaches past the seam.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from rucourse.clock import Clock
from rucourse.course import Course
from rucourse.outcome import read_reply
from rucourse.paths import CoursePaths
from rucourse.runner import CourseRunner, RunOutcome
from rucourse.settings import CourseSettings


class QuietSession:
    """The session has its own tests; here it must not touch the network."""

    checked_at: datetime | None = None
    renewing = False

    async def cookies(self, **_kw: object) -> dict[str, str]:
        return {"SESSION": "s"}

    async def check(self, _client: object) -> None:
        return None

    async def renew(self, _client: object) -> None:
        return None


class StubClient:
    """Fake client that gives a seat on the nth request."""

    def __init__(self, *, succeed_after: int = 1) -> None:
        self.succeed_after = succeed_after
        self.attempts: dict[str, int] = {}
        self.cookies: dict[str, str] = {"SESSION": "old", "token": "old"}

    async def select(self, name: str, _payload: dict[str, Any]) -> Any:
        self.attempts[name] = self.attempts.get(name, 0) + 1
        won = self.attempts[name] >= self.succeed_after
        code = "success" if won else "eywxt.save.stuLimit.error"
        return read_reply(name, {"errorCode": code})

    def update_cookies(self, cookies: Mapping[str, str]) -> None:
        self.cookies = dict(cookies)

    async def read_clock(self) -> None:
        return None


class _Reusable:
    """Hands the same stub client to the `async with` in run()."""

    def __init__(self, client: object) -> None:
        self.client = client

    async def __aenter__(self) -> object:
        return self.client

    async def __aexit__(self, *_exc: object) -> None:
        return None


def _factory_for(client: object) -> Any:
    def factory(**_kwargs: Any) -> _Reusable:
        return _Reusable(client)

    return factory


def runner_for(
    tmp_path: Path,
    courses: list[Course],
    client: object,
    *,
    settings: CourseSettings,
    clock: Clock | None = None,
    session: object | None = None,
    stop_time: datetime | None = None,
) -> CourseRunner:
    paths = CoursePaths.create(tmp_path)
    paths.ensure()
    paths.courses_file.write_text(
        json.dumps([course.payload for course in courses]), encoding="utf-8"
    )
    return CourseRunner(
        paths=paths,
        settings=settings,
        clock=clock,
        session=cast(Any, session or QuietSession()),
        client_factory=_factory_for(client),
        stop_time=stop_time,
    )


async def drive(
    tmp_path: Path,
    courses: list[Course],
    client: object,
    *,
    settings: CourseSettings,
    clock: Clock | None = None,
    session: object | None = None,
    stop_time: datetime | None = None,
) -> RunOutcome:
    runner = runner_for(
        tmp_path,
        courses,
        client,
        settings=settings,
        clock=clock,
        session=session,
        stop_time=stop_time,
    )
    return await runner.run()
