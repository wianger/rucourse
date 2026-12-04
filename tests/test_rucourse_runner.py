from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from driving import (  # type: ignore[import-untyped]
    StubClient,
    drive,
    runner_for,
)
from fake_clock import FakeClock  # type: ignore[import-untyped]
from rucourse.course import Course
from rucourse.courses import load_courses, save_courses
from rucourse.outcome import read_reply
from rucourse.paths import CoursePaths
from rucourse.runner import CourseRunner
from rucourse.settings import CourseSettings

SETTINGS = CourseSettings(silent=True)


def _runner(tmp_path: Path) -> CourseRunner:
    return CourseRunner(paths=CoursePaths.create(tmp_path), settings=SETTINGS)


def _courses(count: int) -> list[Course]:
    return [
        Course.from_payload(
            {"ktmc_name": f"course-{index}", "jczy013id": "2026-2027-1"}, index
        )
        for index in range(count)
    ]


async def test_a_run_ends_when_every_course_is_selected(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    client = StubClient(succeed_after=3)
    clock = FakeClock()

    with caplog.at_level("INFO", logger="rucourse"):
        outcome = await clock.run(
            drive(tmp_path, _courses(3), client, settings=SETTINGS, clock=clock)
        )

    assert outcome.pending == []
    assert outcome.reason == "every course resolved"
    assert sorted(outcome.selected) == ["course-0", "course-1", "course-2"]
    assert "Won course-0" in caplog.text


def test_the_stop_time_caps_the_interlude(tmp_path: Path) -> None:
    """--until 08:00 means 08:00, not the next round opening after it."""
    interlude = _runner(tmp_path).interlude
    capped = interlude._capped  # pyright: ignore[reportPrivateUsage]

    assert capped(240, None) == 240
    assert 25 <= capped(240, datetime.now() + timedelta(seconds=30)) <= 30
    assert capped(240, datetime.now() - timedelta(seconds=1)) == 0


def test_handle_result_announces_a_course_once(tmp_path: Path) -> None:
    runner = _runner(tmp_path)
    courses = _courses(1)
    course = courses[0]
    played: list[int] = []
    runner.reporter.player.play = lambda: played.append(1)  # pyright: ignore[reportAttributeAccessIssue]
    reply = read_reply(course.name, {"errorCode": "success"})

    # Concurrently, several requests for one course can all report success.
    runner._handle_reply(reply, course, courses)  # pyright: ignore[reportPrivateUsage]
    runner._handle_reply(reply, course, courses)  # pyright: ignore[reportPrivateUsage]

    assert courses == []
    assert played == [1]


def test_a_win_is_announced_even_when_an_already_taken_reply_overtakes_it(
    tmp_path: Path,
) -> None:
    """The academic system answers the second request once the first commits.

    That "already taken" can come back before the "selected" that caused it,
    and the seat is still won. It used to end the night with the course
    announced as merely already taken, absent from both the selected and the
    pending list, and no chime -- the one piece of good news, swallowed.
    """
    runner = _runner(tmp_path)
    courses = _courses(1)
    course = courses[0]
    played: list[int] = []
    runner.reporter.player.play = lambda: played.append(1)  # pyright: ignore[reportAttributeAccessIssue]

    overtaking = read_reply(course.name, {"errorCode": "eywxt.save.cantXkByCopy.error"})
    runner._handle_reply(overtaking, course, courses)  # pyright: ignore[reportPrivateUsage]
    won = read_reply(course.name, {"errorCode": "success"})
    runner._handle_reply(won, course, courses)  # pyright: ignore[reportPrivateUsage]

    assert runner.ledger.selected == [course.name]
    assert played == [1]


def test_unknown_code_warning_skips_our_own_transport_codes(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    runner = _runner(tmp_path)
    courses = _courses(1)
    course = courses[0]

    with caplog.at_level("WARNING", logger="rucourse"):
        runner._handle_reply(  # pyright: ignore[reportPrivateUsage]
            read_reply(course.name, {"errorCode": "transport_error:ConnectTimeout"}),
            course,
            courses,
        )
        runner._handle_reply(  # pyright: ignore[reportPrivateUsage]
            read_reply(course.name, {"errorCode": "something.new.from.the.server"}),
            course,
            courses,
        )

    assert "transport_error" not in caplog.text
    assert "something.new.from.the.server" in caplog.text


class _DyingClient:
    """Answers 401 until it is handed fresh cookies, then succeeds."""

    def __init__(self) -> None:
        self.cookies: dict[str, str] = {"SESSION": "old"}
        self.replies: list[str] = []

    async def select(self, name: str, _payload: dict[str, Any]) -> Any:
        await asyncio.sleep(0)
        if self.cookies["SESSION"] == "old":
            code = "session_lost:HTTP 401"
        else:
            code = "success"
        self.replies.append(code)
        return read_reply(name, {"errorCode": code})

    def update_cookies(self, cookies: Mapping[str, str]) -> None:
        self.cookies = dict(cookies)

    async def warm_up(self) -> int:
        return 1


class _RenewingSession:
    checked_at = None
    renewing = False

    def __init__(self) -> None:
        self.renewals = 0

    async def cookies(self) -> dict[str, str]:
        return {"SESSION": "old"}

    async def check(self, _client: object) -> None:
        return None

    async def renew(self, client: Any) -> None:
        self.renewals += 1
        client.update_cookies({"SESSION": "fresh"})


async def test_a_lost_session_inside_a_round_is_renewed_at_once(
    tmp_path: Path,
) -> None:
    """A 401 on a real request is proof, and every request after it would say
    the same -- so the round stops on the first one and the run signs in
    there and then, rather than finding out at the next check. See ADR-0005."""
    session = _RenewingSession()
    client = _DyingClient()

    clock = FakeClock()
    outcome = await clock.run(
        drive(
            tmp_path,
            _courses(1),
            client,
            settings=SETTINGS,
            session=session,
            clock=clock,
        )
    )

    assert session.renewals == 1
    # One reply proved it; nothing more was sent on the dead session.
    assert client.replies == ["session_lost:HTTP 401", "success"]
    assert outcome.pending == []


async def test_a_won_course_leaves_the_list_on_disk(tmp_path: Path) -> None:
    """The next run must not ask for a seat already won. Only a win: a spent
    quota may be worth asking about tomorrow, and stays on disk -- though it
    leaves this run's list, which it never used to: `Tally.record` returned
    None, so no reply ever counted as resolving."""
    paths = CoursePaths.create(tmp_path)
    courses = _courses(2)
    save_courses(paths, courses)
    runner = _runner(tmp_path)
    pending = list(courses)

    won = read_reply("course-0", {"errorCode": "success"})
    runner._handle_reply(won, courses[0], pending)  # pyright: ignore[reportPrivateUsage]
    full = read_reply("course-1", {"errorCode": "eywxt.save.msLimit.error"})
    runner._handle_reply(full, courses[1], pending)  # pyright: ignore[reportPrivateUsage]

    assert pending == []
    assert [c.name for c in load_courses(paths)] == ["course-1"]


async def test_a_run_that_breaks_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nobody is at the terminal; a run must never end without a word."""
    said: list[str] = []
    clock = FakeClock()
    runner = runner_for(
        tmp_path, _courses(1), StubClient(), settings=SETTINGS, clock=clock
    )
    monkeypatch.setattr(runner.reporter, "alarm", said.append)

    async def broken(*_args: object, **_kwargs: object) -> None:
        raise LookupError("boom")

    monkeypatch.setattr(runner.interlude, "wait", broken)
    with pytest.raises(LookupError):
        await clock.run(runner.run())

    assert len(said) == 1
    assert "boom" in said[0]


@pytest.mark.parametrize("timed_out", [True, False])
async def test_a_win_whose_reply_was_lost_is_still_a_win(
    timed_out: bool, tmp_path: Path
) -> None:
    """The seat is ours, but only the retry's "already taken" says so. Without
    a lost reply, "already taken" means what it says."""
    courses = _courses(1)
    runner = _runner(tmp_path)
    save_courses(runner.paths, courses)
    pending = list(courses)

    taken = read_reply("course-0", {"errorCode": "eywxt.save.cantXkByCopy.error"})
    if timed_out:
        lost = read_reply("course-0", {"errorCode": "transport_error:ReadTimeout"})
        lost = replace(lost, unanswered=True)
        runner._handle_reply(lost, courses[0], pending)  # pyright: ignore[reportPrivateUsage]
    runner._handle_reply(taken, courses[0], pending)  # pyright: ignore[reportPrivateUsage]

    assert pending == []
    assert runner.ledger.selected == (["course-0"] if timed_out else [])
    assert len(load_courses(runner.paths)) == (0 if timed_out else 1)


async def test_a_win_is_announced_even_if_the_list_cannot_be_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = _runner(tmp_path)
    courses = _courses(1)
    pending = list(courses)
    sent: list[str] = []
    monkeypatch.setattr(runner.reporter.notifier, "send", sent.append)

    def full_disk(*_args: object) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr("rucourse.runner.save_courses", full_disk)
    won = read_reply("course-0", {"errorCode": "success"})
    runner._handle_reply(won, courses[0], pending)  # pyright: ignore[reportPrivateUsage]

    assert sent == ["Won course-0"]
    assert pending == []
