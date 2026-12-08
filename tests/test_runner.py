import asyncio
from collections.abc import Mapping
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from cookie_checks import always_invalid
from driving import (
    StubClient,
    drive,
    runner_for,
)
from fake_clock import FakeClock
from rich.console import Console

from rucourse import session as session_module
from rucourse.course import Course
from rucourse.courses import load_courses, save_courses
from rucourse.mail import Mail
from rucourse.outcome import SELECTION_OVER_CODE, read_reply
from rucourse.paths import CoursePaths
from rucourse.runner import CourseRunner
from rucourse.session import SessionKeeper
from rucourse.settings import CourseSettings
from rucourse.ui import RunDashboard
from rucourse.window import Phase

SETTINGS = CourseSettings()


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
    assert outcome.reason == "每门课都有了结果"
    assert sorted(outcome.selected) == ["course-0", "course-1", "course-2"]
    assert "选上了 course-0" in caplog.text


class _OverClient(StubClient):
    """Says the selection period is over, to every request."""

    def __init__(self) -> None:
        super().__init__()
        self.sent = 0

    async def select(self, name: str, _payload: dict[str, Any]) -> Any:
        self.sent += 1
        return read_reply(name, {"errorCode": SELECTION_OVER_CODE})


async def test_a_run_stops_once_the_system_says_selection_is_over(
    tmp_path: Path,
) -> None:
    client = _OverClient()
    clock = FakeClock()

    outcome = await clock.run(
        drive(tmp_path, _courses(2), client, settings=SETTINGS, clock=clock)
    )

    assert outcome.reason == "教务系统说选课已结束"
    assert outcome.pending == ["course-0", "course-1"]
    # One Round at most, and cut short: the first answer stops the sending.
    assert client.sent <= 2


def test_handle_reply_announces_a_course_once(tmp_path: Path) -> None:
    runner = _runner(tmp_path)
    courses = _courses(1)
    course = courses[0]
    played: list[str] = []

    def play(mail: Mail) -> None:
        played.append(mail.title)

    runner.reporter.notifier.send = play
    reply = read_reply(course.name, {"errorCode": "success"})

    # Concurrently, several requests for one course can all report success.
    runner._handle_reply(reply, course, courses)
    runner._handle_reply(reply, course, courses)

    assert courses == []
    assert played == [f"选上了 {course.name}"]


def test_a_win_is_announced_even_when_an_already_taken_reply_overtakes_it(
    tmp_path: Path,
) -> None:
    """The academic system answers the second request once the first commits.

    That "already taken" can come back before the "selected" that caused it,
    and the seat is still won: announced and notified as a win, not as merely
    already taken.
    """
    runner = _runner(tmp_path)
    courses = _courses(1)
    course = courses[0]
    played: list[str] = []

    def play(mail: Mail) -> None:
        played.append(mail.title)

    runner.reporter.notifier.send = play

    overtaking = read_reply(course.name, {"errorCode": "eywxt.save.cantXkByCopy.error"})
    runner._handle_reply(overtaking, course, courses)
    won = read_reply(course.name, {"errorCode": "success"})
    runner._handle_reply(won, course, courses)

    assert runner.ledger.selected == [course.name]
    assert played == [f"选上了 {course.name}"]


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

    async def read_clock(self) -> None:
        return None


class _RenewingSession:
    checked_at = None
    renewing = False
    failed_after = None

    def __init__(self) -> None:
        self.renewals = 0

    async def cookies(self, **_kw: object) -> dict[str, str]:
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


def test_a_lost_session_stops_the_round_not_the_run(tmp_path: Path) -> None:
    """The screen must not say the night is over while it signs in again."""
    runner = _runner(tmp_path)
    runner.ledger.session_lost = True
    assert not runner._sending()
    assert runner.phase() is not Phase.FINISHED


async def test_a_won_course_leaves_the_list_on_disk(tmp_path: Path) -> None:
    """The next run must not ask for a seat already won. Only a win: a spent
    quota may be worth asking about tomorrow, and stays on disk, though it
    leaves this run's list."""
    paths = CoursePaths.create(tmp_path)
    courses = _courses(2)
    save_courses(paths, courses)
    runner = _runner(tmp_path)
    pending = list(courses)

    won = read_reply("course-0", {"errorCode": "success"})
    runner._handle_reply(won, courses[0], pending)
    full = read_reply("course-1", {"errorCode": "eywxt.save.msLimit.error"})
    runner._handle_reply(full, courses[1], pending)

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
    monkeypatch.setattr(
        runner.reporter.notifier, "send", lambda mail: said.append(mail.text())
    )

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
        runner._handle_reply(lost, courses[0], pending)
    runner._handle_reply(taken, courses[0], pending)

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
    monkeypatch.setattr(
        runner.reporter.notifier, "send", lambda mail: sent.append(mail.title)
    )

    def full_disk(*_args: object) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr("rucourse.runner.save_courses", full_disk)
    won = read_reply("course-0", {"errorCode": "success"})
    runner._handle_reply(won, courses[0], pending)

    assert sent == ["选上了 course-0"]
    assert pending == []


class _UnreachableSignOn:
    """A saved session the system refuses, and a sign-in that fails at once."""

    def __init__(self) -> None:
        self.tries = 0

    async def ensure_session(self, _domain: str) -> dict[str, str]:
        return {"SESSION": "old"}

    async def saved_session(self, _domain: str) -> dict[str, str]:
        return {"SESSION": "old"}

    async def interactive_login(self, **_kwargs: object) -> dict[str, str]:
        self.tries += 1
        msg = "统一身份认证连不上"
        raise RuntimeError(msg)


async def test_a_sign_in_that_fails_at_once_waits_for_the_next_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Window it failed in is still open, but a Round there would only be
    refused again, and count as one, so a second sign-in went in seconds on."""
    monkeypatch.setattr(session_module, "check_cookies_detailed", always_invalid)
    clock = FakeClock()
    sign_on = _UnreachableSignOn()
    runners: list[CourseRunner] = []
    keeper = SessionKeeper(
        login_session=cast(Any, sign_on),
        dashboard=RunDashboard(Console(), enabled=False, clock=clock),
        rounds=lambda: runners[0].ledger.rounds,
        notify=lambda _mail: None,
    )
    runner = runner_for(
        tmp_path,
        _courses(1),
        _DyingClient(),
        settings=SETTINGS,
        clock=clock,
        session=keeper,
        stop_time=clock.now() + timedelta(minutes=11),
    )
    runners.append(runner)

    await clock.run(runner.run())

    # Eleven minutes hold two or three Marks: one Round and one try at each.
    assert runner.ledger.rounds in {2, 3}
    assert sign_on.tries == runner.ledger.rounds
