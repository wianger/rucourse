from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Protocol

from rich.console import Console
from ruclogin import LoginSession, SessionState, check_cookies_detailed

from .client import CourseClient
from .clock import Clock, ServerClock, SystemClock
from .course import Course, validate_courses, warn_if_not_current
from .courses import load_courses, load_headers
from .outcome import (
    REJECT_ERROR_CODES,
    SelectionResult,
)
from .pacing import RateController, RateLimiter
from .paths import CoursePaths
from .player import Player
from .reporting import RunReporter
from .round import CourseSelector, Round
from .session import SessionKeeper
from .settings import CourseSettings, load_settings
from .stats import RunStats
from .ui import RunDashboard
from .window import RoundWindow

LOGGER = logging.getLogger("ruccourse")


async def _nothing() -> None:
    """A warm-up that is not worth doing."""
    return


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
        stats: RunStats,
        dashboard: RunDashboard,
        login_session: LoginSession,
        session: SessionKeeper,
        player: Player,
        limiter: RateLimiter,
        selector: CourseSelector,
        reporter: RunReporter,
        client_factory: ClientFactory = CourseClient,
        deadline: datetime | None = None,
    ) -> None:
        self.paths = paths
        self.settings = settings
        # Two clocks, never interchangeable: rounds are aimed on the server's,
        # while the stop time and everything on screen are on this machine's.
        # See ADR-0002.
        self.clock = clock
        self.server_clock = server_clock
        self.window = window
        self.stats = stats
        self.dashboard = dashboard
        self.login_session = login_session
        self.session = session
        self.player = player
        self.limiter = limiter
        self.selector = selector
        self.reporter = reporter
        # The last collaborator, and the one that makes a whole run testable:
        # a fake here means a test can drive run() without a network.
        self.client_factory = client_factory
        self.deadline = deadline
        self.selected: list[str] = []
        self.pending: list[Course] = []
        self.idle = False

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
        return cls(
            paths=paths,
            settings=settings,
            clock=clock,
            server_clock=server_clock,
            window=RoundWindow(settings, server_clock, clock),
            stats=stats,
            dashboard=dashboard,
            login_session=login_session,
            session=session
            or SessionKeeper(
                login_session=login_session,
                settings=settings,
                dashboard=dashboard,
            ),
            player=Player(paths.package_ring_file, silent=settings.silent),
            limiter=limiter,
            selector=CourseSelector(settings.priority_weight),
            reporter=RunReporter(
                settings=settings,
                stats=stats,
                dashboard=dashboard,
                controller=RateController(limiter, settings),
                known_error_codes=REJECT_ERROR_CODES,
            ),
            client_factory=client_factory or CourseClient,
            deadline=deadline,
        )

    def validate_settings(self) -> None:
        if self.settings.requests_per_second > self.settings.request_speed_hard_limit:
            msg = (
                f"requests_per_second={self.settings.requests_per_second} exceeds "
                f"request_speed_hard_limit={self.settings.request_speed_hard_limit}; "
                "refusing to start."
            )
            raise ValueError(msg)

    async def check(self) -> str:
        """Preflight everything a run needs, without signing in or requesting."""
        # Including the settings: a preflight that passes and a run that then
        # refuses to start is the worst possible time to find out.
        self.validate_settings()
        courses = load_courses(self.paths)
        if not courses:
            msg = f"Course list is empty: {self.paths.courses_file}"
            raise ValueError(msg)
        headers = load_headers(self.paths)
        if not headers:
            msg = f"Headers file is empty or malformed: {self.paths.headers_file}"
            raise ValueError(msg)
        validate_courses(courses)
        warn_if_not_current(courses)
        cookies = await self.login_session.get_cookies(
            cache=True, domain="jw", interactive=False
        )
        if not cookies:
            msg = (
                "Not authenticated against the academic system; "
                "run `ruclogin login` first."
            )
            raise RuntimeError(msg)
        check = await check_cookies_detailed(
            cookies,
            "jw",
            timeout=self.settings.cookies_check_timeout_seconds,
        )
        if check.state is SessionState.UNREACHABLE:
            # Sending the user off to sign in again would be the wrong advice:
            # the saved session was never given a chance to prove itself.
            msg = (
                "Could not reach the academic system to verify the session; "
                "check the network (or the VPN) and try again."
            )
            raise RuntimeError(msg)
        if check.state is SessionState.EXPIRED:
            msg = "The saved session has expired; run `ruclogin login` again."
            raise RuntimeError(msg)
        return check.message or "Session accepted by the academic system."

    async def run(self, *, burst: bool = False) -> None:
        self.validate_settings()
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
            "Starting: %s, %s course(s) at %.1f req/s (max %s in flight)",
            semester,
            len(courses),
            self.settings.requests_per_second,
            self.settings.max_concurrent_requests,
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
                    await self._warm_up(client)
                    await self._request_loop(
                        client,
                        courses,
                        burst=burst,
                        started_at=start,
                        stop_signal=stop_signal,
                    )
                    stop_signal.set()
        finally:
            stop_signal.set()
            self.player.stop()
            # In the finally block so an interrupted run still reports where it
            # got to -- that is exactly when the user most wants to know.
            self.reporter.summary(
                self.clock.monotonic() - start,
                self.selected,
                [course.name for course in self.pending],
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
                not self._window_applies(burst=burst, started_at=started_at)
                or self.window.is_open()
            ),
            is_finished=self._past_deadline,
            on_result=self._handle_result,
        )
        while courses:
            if self._past_deadline():
                LOGGER.info("Reached the configured stop time.")
                break
            if self._window_applies(burst=burst, started_at=started_at):
                await self._idle_until_next_round(client, courses)
                if not courses or self._past_deadline():
                    break
            await round_.run(courses)
        if not courses:
            LOGGER.info("All courses resolved")
        stop_signal.set()

    def _past_deadline(self) -> bool:
        return self.deadline is not None and self.clock.now() >= self.deadline

    def _capped_wait(self, wait_seconds: float) -> float:
        """Never idle past the stop time -- `--until 08:00` means 08:00."""
        if self.deadline is None:
            return wait_seconds
        left = (self.deadline - self.clock.now()).total_seconds()
        return min(wait_seconds, max(left, 0.0))

    async def _idle_until_next_round(
        self,
        client: CourseClient,
        courses: list[Course],
    ) -> None:
        """Sit out the wait before the next round, if there is one to sit out."""
        if self.window.is_open():
            return
        # Read the wait now, not before the round drained: an in-flight request
        # can take as long as the request timeout to finish, and waiting out a
        # figure taken before that sleeps straight through the round it was
        # meant to catch.
        until_open = self.window.wait_seconds()
        wait_seconds = self._capped_wait(until_open)
        # A wait the stop time cut short ends the run rather than opening a
        # round, and warming a pool for a round that will never happen only
        # pushes the stop past the second it was asked for.
        ending = wait_seconds < until_open
        if wait_seconds > 0:
            self.idle = True
            try:
                await self.window.idle(
                    wait_seconds,
                    refresh=lambda: self.session.refresh(client),
                    warm_up=_nothing if ending else (lambda: self._warm_up(client)),
                )
            finally:
                self.idle = False
        self.stats.start_round(courses)
        self.reporter.start_round()

    def _handle_result(
        self,
        result: SelectionResult,
        course: Course,
        courses: list[Course],
    ) -> None:
        self.stats.record(course, result)
        self.reporter.note(result)
        if not result.resolved:
            return
        won = result.selected and result.course_name not in self.selected
        # Several requests for one course can be in flight at once; only the one
        # that actually removes it from the list announces the outcome.
        removed = self._remove(course, courses)
        # Unless it says a seat was won. The academic system answers a second
        # request with "already taken" once the first has committed, and that
        # reply can overtake the success that caused it -- which used to end
        # the night with the won course announced as merely already taken,
        # missing from both the selected and the pending list, and no chime.
        if removed or won:
            LOGGER.info(result.message)
        if won:
            self.selected.append(result.course_name)
            self.player.play()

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
                idle_until=self.window.idle_until,
                clock_offset=self.server_clock.offset,
            )
            since_report += tick
            if since_report < self.settings.log_interval_seconds or self.idle:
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

    async def _warm_up(self, client: CourseClient) -> None:
        started = self.clock.monotonic()
        opened = await client.warm_up()
        LOGGER.debug(
            "Warmed %s connection(s) in %.2fs",
            opened,
            self.clock.monotonic() - started,
        )
