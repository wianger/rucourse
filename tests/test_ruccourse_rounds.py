from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any, cast

import pytest
from ruccourse import pacing as pacing_module
from ruccourse import runner as runner_module
from ruccourse import window as window_module
from ruccourse.client import CourseClient
from ruccourse.course import Course
from ruccourse.outcome import classify_result
from ruccourse.paths import CoursePaths
from ruccourse.runner import CourseRunner
from ruccourse.settings import CourseSettings

BASE = datetime(2026, 7, 27, 15, 0, 0)


class FakeClock:
    """One clock for everything: monotonic for the loops, wall for the window."""

    def __init__(self) -> None:
        self.elapsed = 0.0

    def monotonic(self) -> float:
        return self.elapsed

    def now(self) -> datetime:
        return BASE + timedelta(seconds=self.elapsed)

    def advance(self, seconds: float) -> None:
        self.elapsed += seconds


class RecordingClient:
    """Answers instantly and remembers when each request was sent."""

    def __init__(self, clock: FakeClock, *, succeed_after: int) -> None:
        self.clock = clock
        self.succeed_after = succeed_after
        self.sent_at: list[float] = []
        self.attempts: dict[str, int] = {}
        self.warmed_at: list[float] = []

    async def select(self, name: str, _payload: dict[str, Any]) -> Any:
        self.sent_at.append(self.clock.elapsed)
        self.attempts[name] = self.attempts.get(name, 0) + 1
        code = (
            "success"
            if self.attempts[name] >= self.succeed_after
            else "eywxt.save.stuLimit.error"
        )
        return classify_result(name, {"errorCode": code})

    def update_cookies(self, cookies: dict[str, str]) -> None:
        del cookies

    async def warm_up(self) -> int:
        self.warmed_at.append(self.clock.elapsed)
        return 4


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    fake = FakeClock()
    real_sleep = asyncio.sleep

    async def sleep(delay: float) -> None:
        fake.advance(delay)
        # Still yield, so tasks the loop has created actually get to run.
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    monkeypatch.setattr(runner_module, "timer", fake.monotonic)
    monkeypatch.setattr(pacing_module, "timer", fake.monotonic)
    monkeypatch.setattr(window_module, "timer", fake.monotonic)
    return fake


def _runner(tmp_path: Any, clock: FakeClock, **overrides: Any) -> CourseRunner:
    settings = CourseSettings(silent=True, requests_per_second=2, **overrides)
    runner = CourseRunner.create(paths=CoursePaths.create(tmp_path), settings=settings)
    runner.window.clock = cast(Any, clock)

    class QuietSession:
        """The session has its own tests; here it must not open a browser."""

        async def cookies(self) -> dict[str, str]:
            return {"SESSION": "s"}

        async def refresh(self, _client: object) -> None:
            return None

    runner.session = cast(Any, QuietSession())
    return runner


def _position(elapsed: float, settings: CourseSettings) -> float:
    """Where a request landed inside its round, in seconds after the opening."""
    moment = BASE + timedelta(seconds=elapsed)
    into_period = (
        (moment.minute % settings.round_interval_minutes) * 60
        + moment.second
        + moment.microsecond / 1e6
    )
    return (into_period + settings.round_lead_seconds) % (
        settings.round_interval_minutes * 60
    )


def _courses(*names: str) -> list[Course]:
    return [
        Course.from_payload({"ktmc_name": name, "jczy013id": "2026-2027-1"}, position)
        for position, name in enumerate(names)
    ]


async def test_requests_only_go_out_inside_the_window(
    tmp_path: Any,
    clock: FakeClock,
) -> None:
    """The whole point of the round machinery: nothing is sent between rounds.

    Driven end to end rather than method by method -- every timing bug this
    code has had lived in the seam between the window, the drain and the idle,
    which the unit tests each pass individually.
    """
    runner = _runner(tmp_path, clock)
    client = RecordingClient(clock, succeed_after=25)
    courses = _courses("first", "second")

    await asyncio.wait_for(
        runner._request_loop(  # pyright: ignore[reportPrivateUsage]
            cast(CourseClient, client),
            courses,
            burst=False,
            started_at=clock.monotonic(),
            stop_signal=asyncio.Event(),
        ),
        timeout=30,
    )

    assert courses == []
    positions = [_position(sent, runner.settings) for sent in client.sent_at]
    assert positions, "the run sent nothing at all"
    # The clock is read inside the request coroutine, which the event loop only
    # gets to once the next pacing sleep has already moved it on -- hence one
    # pacing interval of slack. The failure this guards against is a request
    # landing in the ~270s quiet stretch between rounds, not a 0.5s tail.
    slack = 1 / runner.settings.requests_per_second
    assert max(positions) <= runner.settings.round_window_seconds + slack
    # It cannot have finished inside one round: 50 requests at 2/s need 25s,
    # and a round is 31s long but starts part-way through here.
    assert clock.elapsed > runner.settings.round_window_seconds


async def test_the_run_crosses_the_gap_and_starts_the_next_round_on_time(
    tmp_path: Any,
    clock: FakeClock,
) -> None:
    runner = _runner(tmp_path, clock)
    client = RecordingClient(clock, succeed_after=40)
    courses = _courses("first", "second")

    await asyncio.wait_for(
        runner._request_loop(  # pyright: ignore[reportPrivateUsage]
            cast(CourseClient, client),
            courses,
            burst=False,
            started_at=clock.monotonic(),
            stop_signal=asyncio.Event(),
        ),
        timeout=30,
    )

    # An interval was crossed: some requests landed in a later round.
    rounds = {int((BASE + timedelta(seconds=s)).minute // 5) for s in client.sent_at}
    assert len(rounds) > 1
    # And the pool was warmed once per interval, before its own round.
    assert client.warmed_at
    period = runner.settings.round_interval_minutes * 60
    for warmed in client.warmed_at:
        until_open = period - _position(warmed, runner.settings)
        assert 0 < until_open <= runner.settings.connection_warmup_seconds


async def test_a_deadline_stops_the_run_between_rounds(
    tmp_path: Any,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """--until has to be honoured without waiting out one more interval."""
    runner = _runner(tmp_path, clock)
    client = RecordingClient(clock, succeed_after=10_000)
    monkeypatch.setattr(runner_module, "datetime", _FrozenDatetime(clock))
    runner.deadline = BASE + timedelta(seconds=45)
    courses = _courses("first")

    await asyncio.wait_for(
        runner._request_loop(  # pyright: ignore[reportPrivateUsage]
            cast(CourseClient, client),
            courses,
            burst=False,
            started_at=clock.monotonic(),
            stop_signal=asyncio.Event(),
        ),
        timeout=30,
    )

    assert courses, "the course was never selected, so it must still be pending"
    assert clock.elapsed < 5 * 60


class _FrozenDatetime(datetime):
    """`datetime.now()` on the fake clock, for the deadline check."""

    _clock: FakeClock

    def __new__(cls, clock: FakeClock) -> Any:
        cls._clock = clock
        return cls

    @classmethod
    def now(cls, tz: Any = None) -> datetime:  # pyright: ignore[reportIncompatibleMethodOverride]
        del tz
        return cls._clock.now()
