from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path
from timeit import default_timer as timer
from typing import Any, cast

import pytest
from cookie_checks import always_invalid, unreachable
from rich.console import Console
from ruccourse import runner as runner_module
from ruccourse.client import CourseClient
from ruccourse.clock import ServerClock, SystemClock
from ruccourse.course import Course
from ruccourse.interlude import Interlude
from ruccourse.outcome import REJECT_ERROR_CODES, classify_result
from ruccourse.pacing import RateController, RateLimiter
from ruccourse.paths import CoursePaths
from ruccourse.reporting import RunReporter
from ruccourse.round import CourseSelector
from ruccourse.runner import CourseRunner
from ruccourse.session import SessionKeeper
from ruccourse.settings import CourseSettings
from ruccourse.stats import RunStats
from ruccourse.ui import RunDashboard
from ruccourse.window import RoundWindow
from ruclogin import LoginSession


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
            return classify_result(name, {"errorCode": code})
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

    async def get_cookies(
        self,
        *,
        cache: bool = True,
        domain: str = "v",
        interactive: bool = True,
    ) -> Any:
        del domain, interactive
        if not cache:
            self.forced_relogin = True
        return dict(self.cookies)


def _runner(tmp_path: Path, **overrides: Any) -> CourseRunner:
    settings = CourseSettings(silent=True, **overrides)
    return CourseRunner.create(paths=CoursePaths.create(tmp_path), settings=settings)


def _courses(count: int) -> list[Course]:
    return [
        Course.from_payload({"ktmc_name": f"course-{index}"}, index)
        for index in range(count)
    ]


def test_rate_limiter_never_divides_by_zero() -> None:
    limiter = RateLimiter(0)
    assert limiter.rate > 0
    limiter.set_rate(-5)
    assert limiter.rate > 0


async def test_request_loop_finishes_when_all_courses_selected(tmp_path: Path) -> None:
    runner = _runner(tmp_path, requests_per_second=500, burst_seconds=3600)
    client = StubClient(succeed_after=3)
    courses = _courses(3)
    stop_signal = asyncio.Event()

    await asyncio.wait_for(
        runner._request_loop(  # pyright: ignore[reportPrivateUsage]
            cast(CourseClient, client),
            courses,
            burst=True,
            started_at=timer(),
            stop_signal=stop_signal,
        ),
        timeout=10,
    )

    assert courses == []
    assert stop_signal.is_set()
    assert set(client.attempts) == {"course-0", "course-1", "course-2"}
    assert all(count >= 3 for count in client.attempts.values())


async def test_request_loop_overlaps_requests(tmp_path: Path) -> None:
    """Requests must overlap, or throughput is capped at one round trip."""
    runner = _runner(
        tmp_path,
        requests_per_second=500,
        max_concurrent_requests=4,
        burst_seconds=3600,
    )
    client = StubClient(latency=0.05, succeed_after=6)
    courses = _courses(4)

    await asyncio.wait_for(
        runner._request_loop(  # pyright: ignore[reportPrivateUsage]
            cast(CourseClient, client),
            courses,
            burst=True,
            started_at=timer(),
            stop_signal=asyncio.Event(),
        ),
        timeout=10,
    )

    assert client.max_inflight > 1
    assert client.max_inflight <= 4


def test_deadline_caps_the_idle(tmp_path: Path) -> None:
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
    result = classify_result(course.name, {"errorCode": "success"})

    # Concurrently, several requests for one course can all report success.
    runner._handle_result(result, course, courses)  # pyright: ignore[reportPrivateUsage]
    runner._handle_result(result, course, courses)  # pyright: ignore[reportPrivateUsage]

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

    overtaking = classify_result(
        course.name, {"errorCode": "eywxt.save.cantXkByCopy.error"}
    )
    runner._handle_result(overtaking, course, courses)  # pyright: ignore[reportPrivateUsage]
    won = classify_result(course.name, {"errorCode": "success"})
    runner._handle_result(won, course, courses)  # pyright: ignore[reportPrivateUsage]

    assert runner.reporter.selected == [course.name]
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

    with caplog.at_level("WARNING", logger="ruccourse"):
        runner._handle_result(  # pyright: ignore[reportPrivateUsage]
            classify_result(
                course.name, {"errorCode": "transport_error:ConnectTimeout"}
            ),
            course,
            courses,
        )
        runner._handle_result(  # pyright: ignore[reportPrivateUsage]
            classify_result(
                course.name, {"errorCode": "something.new.from.the.server"}
            ),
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


async def test_check_never_opens_a_browser_when_signed_out(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`check` is a read-only diagnostic; it must not start an interactive login."""
    paths = _write_courses(tmp_path, [{"ktmc_name": "c", "jczy013id": "2024-2025-1"}])
    runner = CourseRunner.create(paths=paths, settings=CourseSettings(silent=True))

    async def _explode(*_args: object, **_kwargs: object) -> dict[str, str]:
        raise AssertionError("interactive_login must not be reached")

    monkeypatch.setattr(LoginSession, "interactive_login", _explode)
    with pytest.raises(RuntimeError, match="ruclogin login"):
        await runner.check()


async def test_check_blames_the_network_when_it_cannot_reach_the_server(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ "Sign in again" is the wrong advice when the session was never asked."""
    paths = _write_courses(tmp_path, [{"ktmc_name": "c", "jczy013id": "2024-2025-1"}])
    runner = CourseRunner.create(paths=paths, settings=CourseSettings(silent=True))
    monkeypatch.setattr(
        runner, "login_session", StubLoginSession({"SESSION": "s", "token": "t"})
    )
    monkeypatch.setattr(runner_module, "check_cookies_detailed", unreachable)

    with pytest.raises(RuntimeError, match="Could not reach"):
        await runner.check()


async def test_check_reports_a_rejected_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = _write_courses(tmp_path, [{"ktmc_name": "c", "jczy013id": "2024-2025-1"}])
    runner = CourseRunner.create(paths=paths, settings=CourseSettings(silent=True))
    monkeypatch.setattr(
        runner, "login_session", StubLoginSession({"SESSION": "s", "token": "t"})
    )
    monkeypatch.setattr(runner_module, "check_cookies_detailed", always_invalid)

    with pytest.raises(RuntimeError, match="ruclogin login"):
        await runner.check()


async def test_check_refuses_a_rate_the_run_would_refuse(tmp_path: Path) -> None:
    """Finding out at `run` that the rate is illegal is the worst possible time."""
    paths = _write_courses(tmp_path, [{"ktmc_name": "c", "jczy013id": "2024-2025-1"}])
    settings = CourseSettings(
        silent=True, requests_per_second=20, request_speed_hard_limit=10
    )
    runner = CourseRunner.create(paths=paths, settings=settings)

    with pytest.raises(ValueError, match="request_speed_hard_limit"):
        await runner.check()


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
    stats = RunStats()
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
        stats=stats,
        dashboard=dashboard,
        login_session=cast(Any, login_session),
        session=session,
        limiter=limiter,
        selector=CourseSelector(settings.priority_weight),
        reporter=RunReporter(
            settings=settings,
            stats=stats,
            dashboard=dashboard,
            controller=RateController(limiter, settings),
            known_error_codes=REJECT_ERROR_CODES,
            player=cast(Any, player),
        ),
    )
    courses = _courses(1)
    course = courses[0]

    runner._handle_result(  # pyright: ignore[reportPrivateUsage]
        classify_result(course.name, {"errorCode": "success"}),
        course,
        courses,
    )

    assert runner.reporter.selected == [course.name]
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

    with caplog.at_level("INFO", logger="ruccourse"):
        await asyncio.wait_for(runner.run(burst=True), timeout=10)

    assert sorted(runner.reporter.selected) == sorted(["算法", "编译"])
    assert runner.pending == []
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
        request_speed_hard_limit=500,
        **overrides,
    )
    runner = CourseRunner.create(paths=paths, settings=settings)
    runner.session = cast(Any, _QuietSession())

    def factory(**_kwargs: Any) -> _Reusable:
        return _Reusable(client)

    runner.client_factory = cast(Any, factory)
    return runner


class _QuietSession:
    async def cookies(self) -> dict[str, str]:
        return {"SESSION": "s"}

    async def refresh(self, _client: object) -> None:
        return None


class _Reusable:
    """Hands the same stub client to the `async with` in run()."""

    def __init__(self, client: object) -> None:
        self.client = client

    async def __aenter__(self) -> object:
        return self.client

    async def __aexit__(self, *_exc: object) -> None:
        return None
