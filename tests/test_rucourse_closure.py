"""Closure: the academic system has gone away for the night."""

from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from driving import QuietSession, drive  # type: ignore[import-untyped]
from rucourse.client import CourseClient
from rucourse.clock import FakeClock, ServerClock
from rucourse.closure import Closure
from rucourse.course import Course
from rucourse.outcome import Reply, read_reply
from rucourse.settings import CourseSettings

LATE = datetime(2026, 9, 11, 23, 30, 0)
NOT_FOUND = "server_error:404"
NO_SEATS = "eywxt.save.stuLimit.error"


class NightClient:
    """Answers "not found" until a given moment, then like a real system."""

    def __init__(self, clock: FakeClock, *, open_from: float | None = None) -> None:
        self.clock = clock
        self.open_from = open_from
        self.sent_at: list[float] = []

    async def select(self, name: str, _payload: dict[str, Any]) -> Any:
        self.sent_at.append(self.clock.elapsed)
        closed = self.open_from is None or self.clock.elapsed < self.open_from
        return read_reply(name, {"errorCode": NOT_FOUND if closed else NO_SEATS})

    def update_cookies(self, cookies: dict[str, str]) -> None:
        del cookies

    async def warm_up(self) -> int:
        return 4


def _course() -> Course:
    return Course.from_payload({"ktmc_name": "wanted", "jczy013id": "2026-2027-1"}, 0)


def _closure(clock: FakeClock, **overrides: Any) -> tuple[Closure, list[Reply]]:
    replies: list[Reply] = []
    closure = Closure(
        settings=CourseSettings(**overrides),
        clock=clock,
        server_clock=ServerClock(clock),
    )
    return closure, replies


async def test_a_closure_is_waited_out_until_the_system_reopens() -> None:
    clock = FakeClock(LATE)
    closure, replies = _closure(clock)
    client = NightClient(clock)

    await clock.run(
        closure.wait(cast(CourseClient, client), _course(), on_reply=replies.append)
    )

    # 23:30 to 06:00 is six and a half hours, probed every fifteen minutes.
    assert clock.elapsed == pytest.approx(6.5 * 3600)
    assert clock.now() == datetime(2026, 9, 12, 6, 0, 0)
    assert len(client.sent_at) == 25
    assert all(reply.error_code == NOT_FOUND for reply in replies)
    assert closure.closed is False


async def test_a_probe_that_is_answered_ends_the_closure_early() -> None:
    clock = FakeClock(LATE)
    closure, replies = _closure(clock)
    client = NightClient(clock, open_from=50 * 60)

    await clock.run(
        closure.wait(cast(CourseClient, client), _course(), on_reply=replies.append)
    )

    # The fourth probe, at 60 minutes, is the first after the system came back.
    assert clock.elapsed == pytest.approx(4 * 15 * 60)
    assert replies[-1].error_code != NOT_FOUND


async def test_reopens_at_is_a_setting_on_the_server_clock() -> None:
    clock = FakeClock(LATE)
    closure, _replies = _closure(clock, reopens_at=time(5, 30))
    server_clock = closure.server_clock
    # The server is two minutes ahead of us.
    at = clock.now().timestamp()
    server_clock.observe(
        "Fri, 11 Sep 2026 15:32:00 GMT", sent_at=at, received_at=at
    )  # 23:32 in UTC+8

    reopens = closure.reopens_at()

    assert reopens.time() == time(5, 30)
    assert reopens.date() == datetime(2026, 9, 12).date()


async def test_the_stop_time_still_ends_a_run_in_closure() -> None:
    clock = FakeClock(LATE)
    closure, replies = _closure(clock)
    client = NightClient(clock)

    await clock.run(
        closure.wait(
            cast(CourseClient, client),
            _course(),
            on_reply=replies.append,
            stop_time=clock.now() + timedelta(minutes=40),
        )
    )

    assert clock.elapsed == pytest.approx(40 * 60)


async def test_a_round_of_not_found_puts_the_run_into_closure(
    tmp_path: Any,
) -> None:
    """One whole round of "not found" is not noise, and rounds aimed at a
    closed system win nothing -- so the run waits for the morning instead."""
    clock = FakeClock(LATE.replace(minute=29, second=45))
    client = NightClient(clock, open_from=6.5 * 3600)

    outcome = await asyncio.wait_for(
        clock.run(
            drive(
                tmp_path,
                [_course()],
                client,
                settings=CourseSettings(silent=True, requests_per_second=2),
                clock=clock,
                stop_time=clock.now() + timedelta(hours=7),
            )
        ),
        timeout=30,
    )

    assert outcome.pending == ["wanted"]
    # One round, then only a probe every fifteen minutes until six -- not
    # seventy-eight more rounds of sixty requests aimed at nothing.
    overnight = [sent for sent in client.sent_at if 60 < sent < 6.5 * 3600 - 60]
    assert len(overnight) <= 26
    resumed = [sent for sent in client.sent_at if sent >= 6.5 * 3600 - 60]
    assert resumed, "rounds did not resume in the morning"


async def test_a_session_lost_overnight_costs_one_sign_in_and_no_round(
    tmp_path: Path,
) -> None:
    """The probe that ends a Closure finds the Session dead. The sign-in used
    to happen twice, the second time across the first Peak of the morning."""
    clock = FakeClock(LATE)
    reopened = datetime(2026, 9, 12, 5, 10)
    sign_ins: list[datetime] = []
    sent: list[datetime] = []

    class Session(QuietSession):
        alive = True

        async def check(self, client: object) -> None:
            if not self.alive:
                await self.renew(client)

        async def renew(self, _client: object) -> None:
            sign_ins.append(clock.now())
            await clock.sleep(20)
            self.alive = True

    session = Session()

    class Client(NightClient):
        async def select(self, name: str, _payload: dict[str, Any]) -> Any:
            sent.append(clock.now())
            if clock.now() < reopened:
                session.alive = False
                return read_reply(name, {"errorCode": NOT_FOUND})
            code = NO_SEATS if session.alive else "session_lost:HTTP 401"
            return read_reply(name, {"errorCode": code})

    await clock.run(
        drive(
            tmp_path,
            [_course()],
            Client(clock),
            settings=CourseSettings(silent=True),
            clock=clock,
            session=session,
            stop_time=datetime(2026, 9, 12, 5, 22),
        )
    )

    assert len(sign_ins) == 1
    mark = datetime(2026, 9, 12, 5, 20)
    assert sum(abs((at - mark).total_seconds()) <= 2 for at in sent) >= 30
