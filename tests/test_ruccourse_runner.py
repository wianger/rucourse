from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from pathlib import Path
from timeit import default_timer as timer
from typing import Any, cast

import pytest
from ruccourse import runner as runner_module
from ruccourse.client import CourseClient
from ruccourse.models import classify_result
from ruccourse.paths import CoursePaths
from ruccourse.runner import CourseRunner, RateLimiter
from ruccourse.settings import CourseSettings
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


class StubLoginSession:
    def __init__(self, cookies: dict[str, str]) -> None:
        self.cookies = cookies
        self.forced_relogin = False

    async def get_cookies(self, *, cache: bool = True, domain: str = "v") -> Any:
        del domain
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
    runner = _runner(tmp_path, requests_per_second=500, warmup_seconds=3600)
    client = StubClient(succeed_after=3)
    courses = _courses(3)
    stop_signal = asyncio.Event()

    await asyncio.wait_for(
        runner._request_loop(  # pyright: ignore[reportPrivateUsage]
            cast(CourseClient, client),
            courses,
            warmup=True,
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
        warmup_seconds=3600,
    )
    client = StubClient(latency=0.05, succeed_after=6)
    courses = _courses(4)

    await asyncio.wait_for(
        runner._request_loop(  # pyright: ignore[reportPrivateUsage]
            cast(CourseClient, client),
            courses,
            warmup=True,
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
    monkeypatch.setattr(runner_module, "check_cookies_async", _always_valid)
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
    monkeypatch.setattr(runner_module, "check_cookies_async", _always_invalid)
    client = StubClient()

    await runner._refresh_cookies(cast(CourseClient, client))  # pyright: ignore[reportPrivateUsage]

    assert session.forced_relogin is True
    assert client.cookies == {"SESSION": "fresh", "token": "fresh"}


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


def test_wait_window_rejects_out_of_range_values(tmp_path: Path) -> None:
    runner = _runner(tmp_path, gap=5)
    assert runner._should_wait(60) is True  # pyright: ignore[reportPrivateUsage]
    assert runner._should_wait(0) is False  # pyright: ignore[reportPrivateUsage]
    assert runner._should_wait(-10) is False  # pyright: ignore[reportPrivateUsage]
    assert runner._should_wait(5 * 60 - 30) is False  # pyright: ignore[reportPrivateUsage]


def test_gap_below_two_is_rejected() -> None:
    for gap in [0, 1]:
        with pytest.raises(ValueError, match="greater than or equal to 2"):
            CourseSettings(gap=gap)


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


async def _always_valid(cookies: dict[str, str], domain: str = "v") -> str | None:
    del cookies, domain
    return "ok"


async def _always_invalid(cookies: dict[str, str], domain: str = "v") -> str | None:
    del cookies, domain
    return None


def test_semester_label_tolerates_a_missing_code(tmp_path: Path) -> None:
    runner = _runner(tmp_path)
    assert runner._semester_label({"jczy013id": "2023-2024-1"}).startswith("2023-2024")  # pyright: ignore[reportPrivateUsage]
    # A hand-written course file must not crash the run with an IndexError.
    assert runner._semester_label({"ktmc_name": "x"}) == "<unknown>"  # pyright: ignore[reportPrivateUsage]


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


def test_check_rejects_payloads_missing_required_fields(tmp_path: Path) -> None:
    runner = _runner(tmp_path)
    with pytest.raises(ValueError, match="ktmc_name or jczy013id"):
        runner._check_payloads([{"ktmc_name": "c"}])  # pyright: ignore[reportPrivateUsage]


def test_check_rejects_a_course_list_mixing_semesters(tmp_path: Path) -> None:
    runner = _runner(tmp_path)
    courses = [
        {"ktmc_name": "a", "jczy013id": "2024-2025-1"},
        {"ktmc_name": "b", "jczy013id": "2025-2026-1"},
    ]
    with pytest.raises(ValueError, match="mixes semesters"):
        runner._check_payloads(courses)  # pyright: ignore[reportPrivateUsage]
