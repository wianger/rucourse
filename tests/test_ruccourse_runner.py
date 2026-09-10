from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path
from timeit import default_timer as timer
from typing import Any, cast

import pytest
from ruccourse import runner as runner_module
from ruccourse.client import CourseClient
from ruccourse.models import course_name
from ruccourse.outcome import classify_result
from ruccourse.paths import CoursePaths
from ruccourse.runner import CourseRunner, RateLimiter
from ruccourse.settings import CourseSettings
from ruclogin import CookieCheck, LoginSession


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

    async def select(self, payload: dict[str, Any]) -> Any:
        name = str(payload["ktmc_name"])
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
            return classify_result(payload, {"errorCode": code})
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
    return CourseRunner(paths=CoursePaths.create(tmp_path), settings=settings)


def _courses(count: int) -> list[dict[str, Any]]:
    return [{"ktmc_name": f"course-{index}"} for index in range(count)]


async def test_rate_limiter_paces_requests() -> None:
    limiter = RateLimiter(50)
    start = timer()
    for _ in range(5):
        await limiter.wait()
    # The first wait returns immediately; the other four cost 1/50s each.
    assert timer() - start >= 4 / 50 * 0.8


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


async def test_refresh_cookies_reaches_the_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = _runner(tmp_path)
    session = StubLoginSession({"SESSION": "fresh", "token": "fresh"})
    monkeypatch.setattr(runner, "login_session", session)
    monkeypatch.setattr(runner_module, "check_cookies_detailed", _always_valid)
    client = StubClient()

    await runner._refresh_cookies(cast(CourseClient, client))  # pyright: ignore[reportPrivateUsage]

    assert client.cookies == {"SESSION": "fresh", "token": "fresh"}
    assert session.forced_relogin is False


async def test_refresh_cookies_relogins_when_invalid(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = _runner(tmp_path)
    session = StubLoginSession({"SESSION": "fresh", "token": "fresh"})
    monkeypatch.setattr(runner, "login_session", session)
    monkeypatch.setattr(runner_module, "check_cookies_detailed", _always_invalid)
    client = StubClient()

    await runner._refresh_cookies(cast(CourseClient, client))  # pyright: ignore[reportPrivateUsage]

    assert session.forced_relogin is True
    assert client.cookies == {"SESSION": "fresh", "token": "fresh"}


async def test_refresh_cookies_keeps_the_session_when_the_check_times_out(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A check that never answered says nothing about the session.

    Treating it as an expiry pops a browser open in the middle of a run and
    stalls the round that was about to start.
    """
    runner = _runner(tmp_path)
    session = StubLoginSession({"SESSION": "fresh", "token": "fresh"})
    monkeypatch.setattr(runner, "login_session", session)
    monkeypatch.setattr(runner_module, "check_cookies_detailed", _unreachable)
    client = StubClient()

    await runner._refresh_cookies(cast(CourseClient, client))  # pyright: ignore[reportPrivateUsage]

    assert session.forced_relogin is False
    assert client.cookies == {"SESSION": "fresh", "token": "fresh"}


def test_rotation_stays_fair_when_a_course_is_removed(tmp_path: Path) -> None:
    """A rotating index skips a course whenever the list shrinks under it."""
    runner = _runner(tmp_path)
    courses = _courses(3)

    for _ in range(3):
        runner._next_course(courses)  # pyright: ignore[reportPrivateUsage]
    courses.remove(courses[0])
    picked = [
        course_name(runner._next_course(courses))  # pyright: ignore[reportPrivateUsage]
        for _ in range(4)
    ]

    assert picked == ["course-1", "course-2", "course-1", "course-2"]


def test_priority_weight_favours_the_top_of_the_list(tmp_path: Path) -> None:
    """Multiplying instead of dividing gave the bottom of the list more requests.

    Invisible at the default weight of 1, which is why it shipped.
    """
    runner = _runner(tmp_path, priority_weight=0.5)
    courses = _courses(2)
    runner._priority = {"course-0": 0, "course-1": 1}  # pyright: ignore[reportPrivateUsage]

    picked = [
        course_name(runner._next_course(courses))  # pyright: ignore[reportPrivateUsage]
        for _ in range(60)
    ]

    assert picked.count("course-0") == 2 * picked.count("course-1")


def test_priority_weight_of_one_shares_requests_equally(tmp_path: Path) -> None:
    runner = _runner(tmp_path, priority_weight=1.0)
    courses = _courses(2)
    runner._priority = {"course-0": 0, "course-1": 1}  # pyright: ignore[reportPrivateUsage]

    picked = [
        course_name(runner._next_course(courses))  # pyright: ignore[reportPrivateUsage]
        for _ in range(60)
    ]

    assert picked.count("course-0") == picked.count("course-1")


async def test_a_failed_relogin_does_not_end_the_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nobody is at the keyboard at 3am; losing the whole run is the worse loss."""
    runner = _runner(tmp_path)
    monkeypatch.setattr(runner_module, "check_cookies_detailed", _always_invalid)

    class RefusingSession(StubLoginSession):
        async def get_cookies(self, **kwargs: Any) -> Any:
            if not kwargs.get("cache", True):
                raise TimeoutError("nobody signed in")
            return dict(self.cookies)

    monkeypatch.setattr(runner, "login_session", RefusingSession({"SESSION": "s"}))

    # Must not raise: the next check is seconds away.
    await runner._refresh_cookies(cast(CourseClient, StubClient()))  # pyright: ignore[reportPrivateUsage]


def test_deadline_caps_the_idle(tmp_path: Path) -> None:
    """--until 08:00 means 08:00, not the next round opening after it."""
    runner = _runner(tmp_path)
    assert runner._capped_wait(240) == 240  # pyright: ignore[reportPrivateUsage]

    runner.deadline = datetime.now() + timedelta(seconds=30)
    assert 25 <= runner._capped_wait(240) <= 30  # pyright: ignore[reportPrivateUsage]

    runner.deadline = datetime.now() - timedelta(seconds=1)
    assert runner._capped_wait(240) == 0  # pyright: ignore[reportPrivateUsage]


def test_handle_result_announces_a_course_once(tmp_path: Path) -> None:
    runner = _runner(tmp_path)
    courses = _courses(1)
    payload = courses[0]
    played: list[int] = []
    runner.player.play = lambda: played.append(1)  # pyright: ignore[reportAttributeAccessIssue]
    result = classify_result(payload, {"errorCode": "success"})

    # Concurrently, several requests for one course can all report success.
    runner._handle_result(result, payload, courses)  # pyright: ignore[reportPrivateUsage]
    runner._handle_result(result, payload, courses)  # pyright: ignore[reportPrivateUsage]

    assert courses == []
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


async def test_idle_recomputes_the_wait_after_draining(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Draining can take as long as the request timeout; the wait must re-read
    the clock afterwards instead of sleeping out a figure from before it."""
    runner = _runner(tmp_path)
    waits = iter([200.0, 0.0])
    slept: list[float] = []

    async def slow_drain(_inflight: object) -> None:
        return None

    async def record_wait(wait_seconds: float, **_actions: object) -> None:
        slept.append(wait_seconds)

    monkeypatch.setattr(runner.window, "wait_seconds", lambda: next(waits))
    monkeypatch.setattr(runner, "_drain", slow_drain)
    monkeypatch.setattr(runner.window, "idle", record_wait)

    await runner._idle_until_next_round(  # pyright: ignore[reportPrivateUsage]
        cast(CourseClient, StubClient()),
        _courses(1),
        set(),
    )

    # The round started while the drain was running: nothing left to wait out.
    assert slept == []


def test_report_stays_quiet_while_the_rates_are_still_warming_up(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Early in a round the replies have not landed, so the rate always reads low."""
    runner = _runner(tmp_path, requests_per_second=2)
    runner.stats.reset_interval(["course-0"])
    # Ten seconds in with two replies: well under the throughput threshold.
    runner.stats.started_at = timer() - 10
    runner.stats.interval_requests = 2
    runner.stats.course_info["course-0"].total = 2

    with caplog.at_level("WARNING", logger="ruccourse"):
        runner._report(1)  # pyright: ignore[reportPrivateUsage]

    assert caplog.records == []


def test_report_warns_once_requests_are_actually_rejected(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    runner = _runner(tmp_path, requests_per_second=2)
    runner.stats.reset_interval(["course-0"])
    runner.stats.started_at = timer() - 10
    runner.stats.interval_requests = 2
    runner.stats.interval_unproductive = 2
    runner.stats.course_info["course-0"].total = 2
    runner.stats.course_info["course-0"].unproductive = 2

    with caplog.at_level("WARNING", logger="ruccourse"):
        runner._report(1)  # pyright: ignore[reportPrivateUsage]

    assert "rejected" in caplog.text


def test_report_warns_once_per_round_not_once_per_interval(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The same line every two seconds is fifteen copies of one fact."""
    runner = _runner(tmp_path, requests_per_second=2)
    runner.stats.reset_interval(["course-0"])
    runner.stats.started_at = timer() - 10
    runner.stats.interval_requests = 2
    runner.stats.interval_unproductive = 2
    runner.stats.course_info["course-0"].total = 2
    runner.stats.course_info["course-0"].unproductive = 2

    with caplog.at_level("WARNING", logger="ruccourse"):
        for _ in range(5):
            runner._report(1)  # pyright: ignore[reportPrivateUsage]

    assert len(caplog.records) == 1


def test_report_names_the_network_when_requests_never_arrived(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Saying "rejected" would send the user tuning the wrong knob."""
    runner = _runner(tmp_path, requests_per_second=2)
    runner.stats.reset_interval(["course-0"])
    runner.stats.started_at = timer() - 10
    runner.stats.interval_requests = 4
    runner.stats.interval_unproductive = 4
    runner.stats.interval_undelivered = 3
    runner.stats.course_info["course-0"].total = 4
    runner.stats.course_info["course-0"].unproductive = 4

    with caplog.at_level("WARNING", logger="ruccourse"):
        runner._report(1)  # pyright: ignore[reportPrivateUsage]

    assert "never reached the server" in caplog.text
    assert "rejected" not in caplog.text


def test_unknown_code_warning_skips_our_own_transport_codes(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    runner = _runner(tmp_path)
    courses = _courses(1)
    payload = courses[0]

    with caplog.at_level("WARNING", logger="ruccourse"):
        runner._handle_result(  # pyright: ignore[reportPrivateUsage]
            classify_result(payload, {"errorCode": "transport_error:ConnectTimeout"}),
            payload,
            courses,
        )
        runner._handle_result(  # pyright: ignore[reportPrivateUsage]
            classify_result(payload, {"errorCode": "something.new.from.the.server"}),
            payload,
            courses,
        )

    assert "transport_error" not in caplog.text
    assert "something.new.from.the.server" in caplog.text


def test_gap_below_two_is_rejected() -> None:
    for interval in [0, 1]:
        with pytest.raises(ValueError, match="greater than or equal to 2"):
            CourseSettings(round_interval_minutes=interval)


def test_dynamic_rate_never_exceeds_hard_limit(tmp_path: Path) -> None:
    runner = _runner(
        tmp_path,
        requests_per_second=5,
        request_speed_hard_limit=5.2,
        enabled_dynamic_requests=True,
    )
    runner.stats.interval_requests = 100
    for _ in range(20):
        runner._maybe_adjust_rate(0.0)  # pyright: ignore[reportPrivateUsage]
    assert runner.limiter.rate <= 5.2


async def _always_valid(
    cookies: dict[str, str],
    domain: str = "v",
    *,
    timeout: float = 15.0,
) -> CookieCheck:
    del cookies, domain, timeout
    return CookieCheck(message="ok", reachable=True)


async def _always_invalid(
    cookies: dict[str, str],
    domain: str = "v",
    *,
    timeout: float = 15.0,
) -> CookieCheck:
    del cookies, domain, timeout
    return CookieCheck(message=None, reachable=True)


async def _unreachable(
    cookies: dict[str, str],
    domain: str = "v",
    *,
    timeout: float = 15.0,
) -> CookieCheck:
    del cookies, domain, timeout
    return CookieCheck(message=None, reachable=False)


def test_summary_lists_selected_and_remaining(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    runner = _runner(tmp_path)
    runner.selected = ["course-0"]
    runner.pending = [{"ktmc_name": "course-1"}]
    with caplog.at_level("INFO", logger="ruccourse"):
        runner._log_summary(75.0)  # pyright: ignore[reportPrivateUsage]
    text = caplog.text
    assert "1m15s" in text
    assert "Selected: course-0" in text
    assert "Still unselected: course-1" in text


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
    runner = CourseRunner(paths=paths, settings=CourseSettings(silent=True))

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
    runner = CourseRunner(paths=paths, settings=CourseSettings(silent=True))
    monkeypatch.setattr(
        runner, "login_session", StubLoginSession({"SESSION": "s", "token": "t"})
    )
    monkeypatch.setattr(runner_module, "check_cookies_detailed", _unreachable)

    with pytest.raises(RuntimeError, match="Could not reach"):
        await runner.check()


async def test_check_reports_a_rejected_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = _write_courses(tmp_path, [{"ktmc_name": "c", "jczy013id": "2024-2025-1"}])
    runner = CourseRunner(paths=paths, settings=CourseSettings(silent=True))
    monkeypatch.setattr(
        runner, "login_session", StubLoginSession({"SESSION": "s", "token": "t"})
    )
    monkeypatch.setattr(runner_module, "check_cookies_detailed", _always_invalid)

    with pytest.raises(RuntimeError, match="ruclogin login"):
        await runner.check()


async def test_check_refuses_a_rate_the_run_would_refuse(tmp_path: Path) -> None:
    """Finding out at `run` that the rate is illegal is the worst possible time."""
    paths = _write_courses(tmp_path, [{"ktmc_name": "c", "jczy013id": "2024-2025-1"}])
    settings = CourseSettings(
        silent=True, requests_per_second=20, request_speed_hard_limit=10
    )
    runner = CourseRunner(paths=paths, settings=settings)

    with pytest.raises(ValueError, match="request_speed_hard_limit"):
        await runner.check()
