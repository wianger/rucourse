from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from driving import QuietSession, _factory_for, drive  # type: ignore[import-untyped]
from rich.console import Console
from rucourse.client import CourseClient
from rucourse.clock import ServerClock, SystemClock
from rucourse.course import Course
from rucourse.courses import load_courses, save_courses
from rucourse.interlude import Interlude
from rucourse.ledger import Ledger
from rucourse.outcome import REJECT_ERROR_CODES, read_reply
from rucourse.pacing import RateLimiter
from rucourse.paths import CoursePaths
from rucourse.reporting import RunReporter
from rucourse.round import CourseSelector
from rucourse.runner import CourseRunner
from rucourse.session import SessionKeeper
from rucourse.settings import CourseSettings
from rucourse.ui import RunDashboard
from rucourse.window import RoundWindow


class StubClient:
    """Fake client that records concurrency and cookie updates."""

    def __init__(self, *, latency: float = 0.0, succeed_after: int = 1) -> None:
        self.latency = latency
        self.succeed_after = succeed_after
        self.attempts: dict[str, int] = {}
        self.cookies: dict[str, str] = {"SESSION": "old", "token": "old"}
        self.inflight = 0
        self.max_inflight = 0
        self.warmups = 0

    async def select(self, name: str, _payload: dict[str, Any]) -> Any:
        self.inflight += 1
        self.max_inflight = max(self.max_inflight, self.inflight)
        try:
            if self.latency:
                await asyncio.sleep(self.latency)
            self.attempts[name] = self.attempts.get(name, 0) + 1
            code = (
                "success"
                if self.attempts[name] >= self.succeed_after
                else "eywxt.save.stuLimit.error"
            )
            return read_reply(name, {"errorCode": code})
        finally:
            self.inflight -= 1

    def update_cookies(self, cookies: Mapping[str, str]) -> None:
        self.cookies = dict(cookies)

    async def warm_up(self) -> int:
        self.warmups += 1
        return 4


class StubLoginSession:
    def __init__(self, cookies: dict[str, str]) -> None:
        self.cookies = cookies
        self.forced_relogin = False
        self.waited_for_a_human: bool | None = None

    async def ensure_session(self, domain: str = "v") -> Any:
        del domain
        return dict(self.cookies)

    async def interactive_login(
        self,
        domain: str = "jw",
        *,
        wait_for_human: bool = True,
        **_kwargs: Any,
    ) -> Any:
        del domain
        self.forced_relogin = True
        self.waited_for_a_human = wait_for_human
        return dict(self.cookies)


def _fast(**overrides: Any) -> CourseSettings:
    """Settings for a run that is over in a moment: a long burst, no pacing."""
    return CourseSettings(
        silent=True,
        requests_per_second=500,
        burst_seconds=3600,
        **overrides,
    )


def _runner(tmp_path: Path, **overrides: Any) -> CourseRunner:
    settings = CourseSettings(silent=True, **overrides)
    return CourseRunner.create(paths=CoursePaths.create(tmp_path), settings=settings)


def _courses(count: int) -> list[Course]:
    return [
        Course.from_payload(
            {"ktmc_name": f"course-{index}", "jczy013id": "2026-2027-1"}, index
        )
        for index in range(count)
    ]


def test_rate_limiter_never_divides_by_zero() -> None:
    limiter = RateLimiter(0)
    assert limiter.rate > 0
    limiter.set_rate(-5)
    assert limiter.rate > 0


async def test_a_run_finishes_when_all_courses_are_selected(tmp_path: Path) -> None:
    client = StubClient(succeed_after=3)

    outcome = await asyncio.wait_for(
        drive(tmp_path, _courses(3), client, settings=_fast(), burst=True),
        timeout=10,
    )

    assert outcome.pending == []
    assert outcome.reason == "every course resolved"
    assert sorted(outcome.selected) == ["course-0", "course-1", "course-2"]
    assert set(client.attempts) == {"course-0", "course-1", "course-2"}
    assert all(count >= 3 for count in client.attempts.values())


async def test_a_run_overlaps_requests(tmp_path: Path) -> None:
    """Requests must overlap, or throughput is capped at one round trip."""
    client = StubClient(latency=0.05, succeed_after=6)

    await asyncio.wait_for(
        drive(
            tmp_path,
            _courses(4),
            client,
            settings=_fast(max_concurrent_requests=4),
            burst=True,
        ),
        timeout=10,
    )

    assert client.max_inflight > 1
    assert client.max_inflight <= 4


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


def test_window_settings_must_fit_in_the_gap() -> None:
    with pytest.raises(ValueError, match="must fit in the round interval"):
        CourseSettings(
            round_interval_minutes=2, round_lead_seconds=60, round_window_seconds=61
        )


def test_gap_must_divide_the_hour() -> None:
    with pytest.raises(ValueError, match="must divide 60"):
        CourseSettings(round_interval_minutes=7)
    assert CourseSettings(round_interval_minutes=6).round_interval_minutes == 6


async def test_a_round_that_is_already_open_is_not_slept_through(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Round drains before it returns, so the wait read here is already
    post-drain. If it comes back zero, the next round has started and there is
    nothing to sit out -- sleeping on a stale figure slept through the round."""
    interlude = _runner(tmp_path).interlude
    slept: list[float] = []

    async def record_wait(
        wait_seconds: float, *_args: object, **_kwargs: object
    ) -> None:
        slept.append(wait_seconds)

    monkeypatch.setattr(interlude.window, "wait_seconds", lambda: 0.0)
    monkeypatch.setattr(interlude.window, "is_open", lambda: False)
    monkeypatch.setattr(interlude, "_count_down", record_wait)

    await interlude.wait(cast(CourseClient, StubClient()))

    assert slept == []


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


def test_gap_below_two_is_rejected() -> None:
    for interval in [0, 1]:
        with pytest.raises(ValueError, match="greater than or equal to 2"):
            CourseSettings(round_interval_minutes=interval)


def _write_courses(tmp_path: Path, courses: list[dict[str, Any]]) -> CoursePaths:
    paths = CoursePaths.create(tmp_path)
    paths.ensure()
    paths.courses_file.write_text(json.dumps(courses), encoding="utf-8")
    paths.headers_file.write_text(json.dumps({"User-Agent": "ua"}), encoding="utf-8")
    return paths


def test_a_runner_can_be_built_from_fakes_without_reaching_in(
    tmp_path: Path,
) -> None:
    """Six of the nine collaborators used to be constructed inside __init__,
    so a test wanting a fake had to reassign the attribute afterwards."""
    settings = CourseSettings(silent=True)
    paths = CoursePaths.create(tmp_path)
    paths.ensure()
    clock = SystemClock()
    server_clock = ServerClock(clock)
    player = StubPlayer()
    login_session = StubLoginSession({"SESSION": "x"})
    ledger = Ledger()
    limiter = RateLimiter(settings.requests_per_second)
    dashboard = RunDashboard(Console(), enabled=False)
    window = RoundWindow(settings, server_clock, clock)
    session = SessionKeeper(
        login_session=cast(Any, login_session),
        settings=settings,
        dashboard=dashboard,
    )
    runner = CourseRunner(
        paths=paths,
        settings=settings,
        clock=clock,
        server_clock=server_clock,
        window=window,
        interlude=Interlude(
            settings=settings,
            window=window,
            clock=clock,
            server_clock=server_clock,
            session=session,
        ),
        ledger=ledger,
        dashboard=dashboard,
        login_session=cast(Any, login_session),
        session=session,
        limiter=limiter,
        selector=CourseSelector(settings.preference_weight),
        reporter=RunReporter(
            settings=settings,
            ledger=ledger,
            dashboard=dashboard,
            known_error_codes=REJECT_ERROR_CODES,
            player=cast(Any, player),
        ),
    )
    courses = _courses(1)
    course = courses[0]

    runner._handle_reply(  # pyright: ignore[reportPrivateUsage]
        read_reply(course.name, {"errorCode": "success"}),
        course,
        courses,
    )

    assert runner.ledger.selected == [course.name]
    assert player.played == 1


class StubPlayer:
    def __init__(self) -> None:
        self.played = 0

    def play(self) -> None:
        self.played += 1

    def stop(self) -> None:
        return None


async def test_a_whole_run_selects_every_course_and_says_so(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The one path nothing could reach before: run() end to end.

    It builds the client itself, so until that became a factory the only way
    to exercise the startup logging, the TaskGroup, the dashboard lifetime and
    the closing summary together was to make real network requests.
    """
    paths = _write_courses(
        tmp_path,
        [
            {"ktmc_name": "算法", "jczy013id": "2026-2027-1"},
            {"ktmc_name": "编译", "jczy013id": "2026-2027-1"},
        ],
    )
    client = StubClient(succeed_after=1)
    runner = _runner_with_client(paths, client, burst_seconds=3600)

    with caplog.at_level("INFO", logger="rucourse"):
        outcome = await asyncio.wait_for(runner.run(burst=True), timeout=10)

    assert sorted(outcome.selected) == sorted(["算法", "编译"])
    assert outcome.pending == []
    text = caplog.text
    assert "Target course 1: 算法" in text
    assert "All courses resolved" in text
    assert "Selected: " in text
    assert "Still unselected" not in text


def _runner_with_client(
    paths: CoursePaths, client: object, **overrides: Any
) -> CourseRunner:
    settings = CourseSettings(
        silent=True,
        requests_per_second=500,
        **overrides,
    )
    return CourseRunner.create(
        paths=paths,
        settings=settings,
        session=cast(Any, QuietSession()),
        client_factory=_factory_for(client),
    )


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

    outcome = await asyncio.wait_for(
        drive(
            tmp_path,
            _courses(1),
            client,
            settings=_fast(max_concurrent_requests=1),
            session=session,
            burst=True,
        ),
        timeout=10,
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
    runner = _runner(tmp_path)
    runner.paths.courses_file.write_text(json.dumps([c.payload for c in _courses(1)]))
    runner.session = cast(Any, QuietSession())
    runner.client_factory = _factory_for(StubClient())
    monkeypatch.setattr(runner.reporter, "alarm", said.append)

    async def broken(*_args: object, **_kwargs: object) -> None:
        raise LookupError("boom")

    monkeypatch.setattr(runner.interlude, "wait", broken)
    with pytest.raises(ExceptionGroup):
        await runner.run()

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
