from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from rich.console import Console
from ruclogin import LoginSession

from .client import CourseClient
from .clock import Clock, ServerClock, SystemClock
from .closure import Closure, is_not_found
from .course import Course, validate_courses, warn_if_not_current
from .courses import load_courses, load_headers
from .interlude import Interlude
from .outcome import (
    REJECT_ERROR_CODES,
    SelectionResult,
)
from .pacing import RateController, RateLimiter
from .paths import CoursePaths
from .player import Player
from .record import RunRecord
from .reporting import ENOUGH_TO_JUDGE, RunReporter
from .round import CourseSelector, Round
from .session import SessionKeeper, SessionLostError
from .settings import CourseSettings, load_settings
from .stats import RunStats
from .ui import RunDashboard
from .window import RoundWindow

LOGGER = logging.getLogger("ruccourse")


class ClientFactory(Protocol):
    """How a run gets the client it sends through."""

    def __call__(
        self,
        *,
        cookies: Mapping[str, str],
        headers: Mapping[str, str],
        settings: CourseSettings,
        server_clock: ServerClock,
        clock: Clock,
    ) -> CourseClient: ...


@dataclass(frozen=True, slots=True)
class RunOutcome:
    """What a run has to say for itself when it is over.

    The one thing `run()` hands back, so nothing has to reach into the runner
    afterwards: the summary, the rehearsal's report and every test read this.
    """

    selected: list[str]
    """Course names won, in the order the news arrived."""
    pending: list[str]
    """Course names still wanted when the run stopped."""
    per_course: list[tuple[str, int, str]]
    """(course, requests, what came back), in the academic system's terms."""
    wins: list[str]
    """Where in its Round each seat was won, one line each."""
    requests: int
    elapsed: float
    record_file: Path | None


class CourseRunner:
    """Runs rounds until the courses, or the time, run out.

    Every collaborator is passed in. The class used to build six of the nine
    itself, which meant a test that wanted a silent Player or a session that
    never opens a browser had to reach in and reassign the attribute after
    construction. Use `create` for the ordinary wiring.
    """

    def __init__(
        self,
        *,
        paths: CoursePaths,
        settings: CourseSettings,
        clock: Clock,
        server_clock: ServerClock,
        window: RoundWindow,
        interlude: Interlude,
        stats: RunStats,
        dashboard: RunDashboard,
        login_session: LoginSession,
        session: SessionKeeper,
        limiter: RateLimiter,
        selector: CourseSelector,
        reporter: RunReporter,
        client_factory: ClientFactory = CourseClient,
        deadline: datetime | None = None,
        record: RunRecord | None = None,
        closure: Closure | None = None,
    ) -> None:
        self.paths = paths
        self.settings = settings
        # Two clocks, never interchangeable: rounds are aimed on the server's,
        # while the stop time and everything on screen are on this machine's.
        # See ADR-0002.
        self.clock = clock
        self.server_clock = server_clock
        self.window = window
        self.interlude = interlude
        self.stats = stats
        self.dashboard = dashboard
        self.login_session = login_session
        self.session = session
        self.limiter = limiter
        self.selector = selector
        self.reporter = reporter
        # The last collaborator, and the one that makes a whole run testable:
        # a fake here means a test can drive run() without a network.
        self.client_factory = client_factory
        self.deadline = deadline
        # Unwritten unless a path is given: the record is evidence for later,
        # and a test driving one Round has no later.
        self.record = record or RunRecord(clock=clock, server_clock=server_clock)
        self.pending: list[Course] = []
        self.closure = closure or Closure(
            settings=settings, clock=clock, server_clock=server_clock
        )
        self._session_lost = False
        """Set by a reply that proves it, mid-round; the round stops on it."""
        self._round_replies = 0
        self._round_not_found = 0

    @classmethod
    def create(
        cls,
        *,
        paths: CoursePaths | None = None,
        settings: CourseSettings | None = None,
        dashboard: RunDashboard | None = None,
        deadline: datetime | None = None,
        clock: Clock | None = None,
        session: SessionKeeper | None = None,
        client_factory: ClientFactory | None = None,
    ) -> CourseRunner:
        """Wire up a runner the ordinary way, for the CLI.

        The session and the client may be supplied instead of built, which is
        how a simulated run replaces the network without any caller having to
        reassign an attribute after construction.
        """
        paths = paths or CoursePaths.create()
        paths.ensure()
        settings = settings or load_settings(paths)
        clock = clock or SystemClock()
        # Always a real dashboard; a disabled one renders nothing.
        dashboard = dashboard or RunDashboard(Console(), enabled=False, clock=clock)
        # Rounds are aimed at a second on the server's clock, not on ours.
        server_clock = ServerClock(clock)
        stats = RunStats(clock=clock)
        limiter = RateLimiter(settings.requests_per_second, clock)
        # One Console for everything on screen: a second one would draw its own
        # live region on top of the dashboard.
        login_session = LoginSession(paths=paths.login_paths, console=dashboard.console)
        window = RoundWindow(settings, server_clock, clock)
        keeper = session or SessionKeeper(
            login_session=login_session,
            settings=settings,
            dashboard=dashboard,
        )
        return cls(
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
                session=keeper,
            ),
            stats=stats,
            dashboard=dashboard,
            login_session=login_session,
            session=keeper,
            limiter=limiter,
            selector=CourseSelector(settings.priority_weight),
            reporter=RunReporter(
                settings=settings,
                stats=stats,
                dashboard=dashboard,
                controller=RateController(limiter, settings),
                known_error_codes=REJECT_ERROR_CODES,
                player=Player(paths.package_ring_file, silent=settings.silent),
            ),
            client_factory=client_factory or CourseClient,
            deadline=deadline,
            record=RunRecord(
                path=paths.run_record_file(clock.now()),
                clock=clock,
                server_clock=server_clock,
            ),
        )

    async def run(self, *, burst: bool = False) -> RunOutcome:
        courses = load_courses(self.paths)
        headers = load_headers(self.paths)
        if not courses:
            msg = "Course list is empty; run `ruccourse collect` first."
            raise ValueError(msg)
        self.pending = courses
        validate_courses(courses)
        warn_if_not_current(courses)
        semester = courses[0].semester_label
        LOGGER.info(
            "Starting: %s, %s course(s) at %.1f req/s (max %s in flight, "
            "%s in the peak)",
            semester,
            len(courses),
            self.settings.requests_per_second,
            self.settings.max_concurrent_requests,
            self.settings.peak_inflight_cap,
        )
        for course in courses:
            LOGGER.info("Target course %s: %s", course.row, course.name)
        LOGGER.info("Rounds: %s", self.window.schedule())
        if not burst:
            LOGGER.info(
                "First round opens at %s",
                self.window.next_open().strftime("%H:%M:%S"),
            )
        if self.deadline is not None:
            LOGGER.info("Stopping at %s", self.deadline.strftime("%Y-%m-%d %H:%M:%S"))
        LOGGER.info("Config: %s", self.paths.config_file)
        LOGGER.info("Log:    %s", self.paths.log_file)
        if self.record.path is not None:
            LOGGER.info("Record: %s", self.record.path)
        cookies = await self.session.cookies()
        stop_signal = asyncio.Event()
        start = self.clock.monotonic()
        self.stats.start_round(courses)
        self.reporter.start_round()
        try:
            with self.dashboard:
                async with (
                    self.client_factory(
                        cookies=cookies,
                        headers=headers,
                        settings=self.settings,
                        server_clock=self.server_clock,
                        clock=self.clock,
                    ) as client,
                    asyncio.TaskGroup() as task_group,
                ):
                    task_group.create_task(
                        self._log_loop(stop_signal, courses, started_at=start)
                    )
                    # Before anything is timed. The pool has to be opened at
                    # some point anyway, and until one reply has been read the
                    # server's clock is a guess -- which is exactly the state
                    # the first idle would otherwise do its reserving in.
                    await self.interlude.warm_up(client)
                    try:
                        await self._request_loop(
                            client,
                            courses,
                            burst=burst,
                            started_at=start,
                            stop_signal=stop_signal,
                        )
                    except SessionLostError as exc:
                        # Ending the run is the point. Carrying on with a dead
                        # session sends nothing that can succeed, for hours,
                        # while looking exactly like a run that is working.
                        self.reporter.alarm(str(exc))
                        raise
                    finally:
                        stop_signal.set()
        finally:
            stop_signal.set()
            # In the finally block so an interrupted run still reports where it
            # got to -- that is exactly when the user most wants to know.
            outcome = self.outcome(self.clock.monotonic() - start)
            self.reporter.summary(outcome)
            self.record.close()
        return outcome

    def outcome(self, elapsed: float) -> RunOutcome:
        return RunOutcome(
            selected=list(self.reporter.selected),
            pending=[course.name for course in self.pending],
            per_course=[
                (counter.name, counter.total, counter.summarise())
                for counter in self.stats.totals.course_totals.values()
            ],
            wins=self.record.describe_wins(),
            requests=self.stats.totals.total_requests,
            elapsed=elapsed,
            record_file=self.record.path,
        )

    async def _request_loop(
        self,
        client: CourseClient,
        courses: list[Course],
        *,
        burst: bool,
        started_at: float,
        stop_signal: asyncio.Event,
    ) -> None:
        """Run rounds until the courses, or the time, run out."""
        round_ = Round(
            client=client,
            settings=self.settings,
            limiter=self.limiter,
            selector=self.selector,
            is_open=lambda: (
                not self._session_lost
                and (
                    not self._window_applies(burst=burst, started_at=started_at)
                    or self.window.is_open()
                )
            ),
            is_finished=self._past_deadline,
            on_result=self._handle_result,
            clock=self.clock,
            # A Burst is aimed at nothing, so it has no Peak.
            in_peak=lambda: (
                self._window_applies(burst=burst, started_at=started_at)
                and self.window.in_peak()
            ),
        )
        while courses:
            if self._past_deadline():
                LOGGER.info("Reached the configured stop time.")
                break
            if self._window_applies(burst=burst, started_at=started_at):
                await self._between_rounds(client, courses)
                if not courses or self._past_deadline():
                    break
            # A Burst is aimed at nothing; a Round is aimed at a mark.
            self.record.start_round(
                mark=(
                    self.window.mark()
                    if self._window_applies(burst=burst, started_at=started_at)
                    else None
                )
            )
            await round_.run(courses)
            self.record.end_round(
                sent=round_.sent_this_round,
                peak_sent=round_.peak_sent,
                peak_inflight=round_.peak_inflight,
            )
            if self._session_lost:
                # Every further request would say the same, so the rest of
                # this round is already lost; the sooner the sign-in starts,
                # the better the chance of being back for the next one -- or
                # for what is left of this one. See ADR-0005.
                self._session_lost = False
                await self.session.renew(client)
            elif self._closed_for_the_night() and courses:
                await self._closure(client, courses)
        if not courses:
            LOGGER.info("All courses resolved")
        stop_signal.set()

    def _closed_for_the_night(self) -> bool:
        """A whole Round of "not found" -- enough of one to be sure."""
        return (
            self._round_replies >= ENOUGH_TO_JUDGE
            and self._round_not_found == self._round_replies
        )

    async def _closure(self, client: CourseClient, courses: list[Course]) -> None:
        self.record.closure(entered=True, resume_at=self.closure.reopens_at())
        try:
            await self.closure.wait(
                client,
                courses[0],
                on_result=lambda result: self._handle_result(
                    result, courses[0], courses
                ),
                stop_time=self.deadline,
            )
        finally:
            self.record.closure(entered=False)

    def _past_deadline(self) -> bool:
        return self.deadline is not None and self.clock.now() >= self.deadline

    async def _between_rounds(
        self,
        client: CourseClient,
        courses: list[Course],
    ) -> None:
        # The Interlude reads the wait itself, after the round has drained: an
        # in-flight request can take as long as the request timeout to finish,
        # and waiting out a figure taken before that sleeps straight through the
        # round it was meant to catch.
        await self.interlude.wait(client, stop_time=self.deadline)
        self.stats.start_round(courses)
        self.reporter.start_round()
        self._round_replies = 0
        self._round_not_found = 0

    def _handle_result(
        self,
        result: SelectionResult,
        course: Course,
        courses: list[Course],
    ) -> None:
        self.stats.record(course, result)
        self.record.record(course, result)
        self.reporter.note(result)
        self._round_replies += 1
        if is_not_found(result):
            self._round_not_found += 1
        if result.session_lost and not self._session_lost:
            self._session_lost = True
            LOGGER.warning("%s; stopping the round to sign in.", result.message)
        if not result.resolved:
            return
        self.reporter.announce(result, removed=self._remove(course, courses))

    @staticmethod
    def _remove(course: Course, courses: list[Course]) -> bool:
        try:
            courses.remove(course)
        except ValueError:
            return False
        return True

    async def _log_loop(
        self,
        stop_signal: asyncio.Event,
        courses: Iterable[Course],
        *,
        started_at: float,
    ) -> None:
        # The dashboard wants a quick tick for its countdown and spinner; the
        # numbers and the rate controller only need log_interval_seconds.
        tick = min(self.settings.log_interval_seconds, 0.5)
        since_report = 0.0
        while not stop_signal.is_set():
            # Wake early when the run ends instead of sleeping out the interval.
            # The wait goes through the clock rather than `asyncio.wait_for`,
            # whose timeout is real time even when nothing else in the run is.
            await self._sleep_or_stop(tick, stop_signal)
            if stop_signal.is_set():
                return
            course_list = list(courses)
            self.dashboard.update(
                stats=self.stats,
                courses=course_list,
                elapsed=self.clock.monotonic() - started_at,
                rate=self.limiter.rate,
                idle_until=self.closure.resume_at or self.interlude.idle_until,
                clock_offset=self.server_clock.offset,
                idle_label="Closed" if self.closure.closed else "Idle",
            )
            since_report += tick
            if (
                since_report < self.settings.log_interval_seconds
                or self.interlude.waiting
                or self.closure.closed
            ):
                # Between rounds nothing is sent, and a "0.00 req/s" line every
                # interval would bury the run in hundreds of useless entries.
                continue
            since_report = 0.0
            self.reporter.report(len(course_list))

    def _window_applies(self, *, burst: bool, started_at: float) -> bool:
        elapsed = self.clock.monotonic() - started_at
        return not (burst and elapsed < self.settings.burst_seconds)

    async def _sleep_or_stop(self, seconds: float, stop_signal: asyncio.Event) -> None:
        """Wait out *seconds* on the clock, or return early once stopped."""
        sleeping = asyncio.create_task(self.clock.sleep(seconds))
        stopping = asyncio.create_task(stop_signal.wait())
        try:
            await asyncio.wait(
                {sleeping, stopping},
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for task in (sleeping, stopping):
                task.cancel()
