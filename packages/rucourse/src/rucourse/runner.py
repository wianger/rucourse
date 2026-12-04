from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

from rich.console import Console
from ruclogin import LoginSession

from .client import CourseClient
from .clock import Clock, ServerClock, SystemClock
from .closure import Closure
from .course import Course, renumber, validate_courses, warn_if_not_current
from .courses import load_courses, load_headers, save_courses
from .interlude import Interlude
from .ledger import Ledger
from .notify import Notifier
from .outcome import (
    REJECT_ERROR_CODES,
    Reply,
)
from .pacing import RateLimiter
from .paths import CoursePaths
from .player import Player
from .reporting import RunReporter
from .round import CourseSelector, Round
from .session import SessionKeeper, SessionLostError
from .settings import CourseSettings, load_settings
from .ui import RunDashboard
from .view import RunView
from .window import Phase, RoundWindow

LOGGER = logging.getLogger("rucourse")

RECENT_ROUNDS = 5
"""How many finished Rounds the screen keeps: at the default interval, the
last twenty-five minutes -- enough to see a trend, few enough to fit."""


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
    reason: str = "interrupted"
    """Why the run stopped, in one phrase: the first line of the closing panel."""
    rehearsal: bool = False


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
        ledger: Ledger,
        dashboard: RunDashboard,
        login_session: LoginSession,
        session: SessionKeeper,
        limiter: RateLimiter,
        selector: CourseSelector,
        reporter: RunReporter,
        client_factory: ClientFactory = CourseClient,
        stop_time: datetime | None = None,
        start_time: datetime | None = None,
        closure: Closure | None = None,
        rehearsal: bool = False,
    ) -> None:
        self.paths = paths
        self.rehearsal = rehearsal
        """A Simulated run: the screen says so, in case anyone forgets."""
        self.settings = settings
        # Two clocks, never interchangeable: rounds are aimed on the server's,
        # while the stop time and everything on screen are on this machine's.
        # See ADR-0002.
        self.clock = clock
        self.server_clock = server_clock
        self.window = window
        self.interlude = interlude
        self.ledger = ledger
        self.dashboard = dashboard
        self.login_session = login_session
        self.session = session
        self.limiter = limiter
        self.selector = selector
        self.reporter = reporter
        # The last collaborator, and the one that makes a whole run testable:
        # a fake here means a test can drive run() without a network.
        self.client_factory = client_factory
        self.stop_time = stop_time
        self.start_time = start_time
        """No Round is aimed before this; Local clock, like the Stop time."""
        self.pending: list[Course] = []
        self._burst_until: float | None = None
        """Monotonic time a Burst ends, while one is in progress."""
        self._round: Round | None = None
        """The Round object, for the screen's in-flight and sent counts."""
        self._finished = False
        """The run is over; the last frame says so whatever the Window says."""
        self._stop_reason: str | None = None
        """Set by whichever exit the run took; unset means somebody stopped it."""
        self.closure = closure or Closure(
            settings=settings, clock=clock, server_clock=server_clock
        )

    @classmethod
    def create(
        cls,
        *,
        paths: CoursePaths | None = None,
        settings: CourseSettings | None = None,
        dashboard: RunDashboard | None = None,
        stop_time: datetime | None = None,
        start_time: datetime | None = None,
        clock: Clock | None = None,
        session: SessionKeeper | None = None,
        client_factory: ClientFactory | None = None,
        rehearsal: bool = False,
        record_path: Path | None = None,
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
        ledger = Ledger(
            clock=clock,
            server_clock=server_clock,
            # A rehearsal names its own: its `paths` is a scratch directory
            # that is gone by morning, and the record is the one thing it
            # should leave behind.
            record_path=record_path or paths.run_record_file(clock.now()),
        )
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
            ledger=ledger,
            dashboard=dashboard,
            login_session=login_session,
            session=keeper,
            limiter=limiter,
            selector=CourseSelector(settings.preference_weight),
            reporter=RunReporter(
                settings=settings,
                ledger=ledger,
                dashboard=dashboard,
                known_error_codes=REJECT_ERROR_CODES,
                player=Player(paths.package_ring_file, silent=settings.silent),
                # A rehearsal sends nothing, and that includes to a phone.
                notifier=Notifier() if rehearsal else Notifier.from_settings(settings),
            ),
            client_factory=client_factory or CourseClient,
            stop_time=stop_time,
            start_time=start_time,
            rehearsal=rehearsal,
        )

    async def run(self, *, burst: bool = False) -> RunOutcome:
        courses = load_courses(self.paths)
        headers = load_headers(self.paths)
        if not courses:
            msg = "Course list is empty; run `rucourse collect` first."
            raise ValueError(msg)
        self.pending = courses
        validate_courses(courses)
        warn_if_not_current(courses)
        self._log_start(courses, burst=burst)
        cookies = await self.session.cookies()
        stop_signal = asyncio.Event()
        start = self.clock.monotonic()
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
                        self._stop_reason = (
                            "the session expired and could not be renewed"
                        )
                        self.reporter.alarm(str(exc))
                        raise
                    except Exception as exc:
                        # Whatever it was, nobody is watching: a run that ends
                        # on its own has to say so.
                        self._stop_reason = "an unexpected error"
                        self.reporter.alarm(f"The run stopped on an error: {exc!r}")
                        raise
                    finally:
                        stop_signal.set()
                # The log loop has stopped; one last frame, so the screen
                # ends on FINISHED rather than on whatever the last tick saw.
                self._finished = True
                self.dashboard.update(self.view(elapsed=self.clock.monotonic() - start))
        finally:
            stop_signal.set()
            # In the finally block so an interrupted run still reports where it
            # got to -- that is exactly when the user most wants to know.
            outcome = self.outcome(self.clock.monotonic() - start)
            self.reporter.summary(outcome)
            self.ledger.close()
        return outcome

    def _log_start(self, courses: list[Course], *, burst: bool) -> None:
        """The facts of the night, at the top of the log: what is wanted, the
        rhythm, when it stops, and where the evidence goes."""
        LOGGER.info(
            "Starting: %s, %s course(s) at %.1f req/s (max %s in flight, "
            "%s in the peak)",
            courses[0].semester_label,
            len(courses),
            self.settings.requests_per_second,
            self.settings.max_concurrent_requests,
            self.settings.peak_inflight_cap,
        )
        for course in courses:
            LOGGER.info("Target course %s: %s", course.row, course.name)
        LOGGER.info("Rounds: %s", self.window.schedule())
        if self.start_time is not None:
            LOGGER.info("Holding until %s", f"{self.start_time:%Y-%m-%d %H:%M:%S}")
        elif not burst:
            LOGGER.info(
                "First round opens at %s", f"{self.window.next_open():%H:%M:%S}"
            )
        if self.stop_time is not None:
            LOGGER.info("Stopping at %s", f"{self.stop_time:%Y-%m-%d %H:%M:%S}")
        LOGGER.info("Config: %s", self.paths.config_file)
        LOGGER.info("Log:    %s", self.paths.log_file)
        if self.ledger.record_file is not None:
            LOGGER.info("Record: %s", self.ledger.record_file)

    def outcome(self, elapsed: float) -> RunOutcome:
        return RunOutcome(
            selected=list(self.ledger.selected),
            pending=[course.name for course in self.pending],
            per_course=self.ledger.per_course(),
            wins=self.ledger.wins(),
            requests=self.ledger.total_requests,
            elapsed=elapsed,
            record_file=self.ledger.record_file,
            reason=self._stop_reason or "interrupted",
            rehearsal=self.rehearsal,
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
        if burst:
            self._burst_until = started_at + self.settings.burst_seconds
        round_ = Round(
            client=client,
            settings=self.settings,
            limiter=self.limiter,
            selector=self.selector,
            phase=self.phase,
            on_reply=self._handle_reply,
            clock=self.clock,
        )
        self._round = round_
        if self.start_time is not None:
            await self.interlude.hold(self.start_time, stop_time=self.stop_time)
        while courses:
            if self._past_stop_time():
                LOGGER.info("Reached the configured stop time.")
                self._stop_reason = "stop time reached"
                break
            aimed = not self.bursting()
            if aimed:
                # The Interlude reads the wait itself, after the round has
                # drained: an in-flight request can take as long as the
                # request timeout to finish, and waiting out a figure taken
                # before that sleeps straight through the round it was meant
                # to catch.
                await self.interlude.wait(client, stop_time=self.stop_time)
                if not courses or self._past_stop_time():
                    if courses:
                        self._stop_reason = "stop time reached"
                    break
            # A Burst is aimed at nothing; a Round is aimed at a mark.
            self.ledger.start_round(courses, mark=self.window.mark() if aimed else None)
            self.reporter.start_round()
            await round_.run(courses)
            self.ledger.end_round(
                sent=round_.sent_this_round,
                peak_sent=round_.peak_sent,
                peak_inflight=round_.peak_inflight,
            )
            self.reporter.end_round()
            if self.ledger.closed_for_the_night() and courses:
                await self._closure(client, courses)
            if self.ledger.session_lost:
                # From the round, or from the probe that ended a Closure. Every
                # further request would say the same, so the sooner the sign-in
                # starts, the better the chance of being back for the next
                # round -- or for what is left of this one. See ADR-0005.
                self.ledger.session_renewed()
                await self.session.renew(client)
        if not courses:
            LOGGER.info("All courses resolved")
            self._stop_reason = "every course resolved"
        stop_signal.set()

    def bursting(self) -> bool:
        return (
            self._burst_until is not None and self.clock.monotonic() < self._burst_until
        )

    def phase(self) -> Phase:
        # The run's own reasons to stop come first; then a Burst, which is
        # aimed at nothing and so has no Peak; then the Window's geometry.
        if self._finished or self.ledger.session_lost or self._past_stop_time():
            return Phase.FINISHED
        if self.interlude.holding:
            return Phase.INTERLUDE
        if self.bursting():
            return Phase.SHOULDER
        return self.window.phase()

    def view(self, *, elapsed: float) -> RunView:
        """Everything the screen shows, taken now."""
        bursting = self.bursting()
        phase = self.phase()
        if bursting or phase is Phase.FINISHED or self.interlude.holding:
            release_at = None
        else:
            # The mark is on the Server clock; the screen is on ours.
            release_at = self.window.mark() - timedelta(
                seconds=self.server_clock.offset
            )
        sent_rate, accepted_rate, _ratio, _worst = self.ledger.rates()
        round_ = self._round
        return RunView(
            now=self.clock.now(),
            phase=phase,
            bursting=bursting,
            release_at=release_at,
            resume_at=self.closure.resume_at,
            next_probe=self.closure.next_probe,
            holding_for=self.interlude.holding_for,
            activity=self.interlude.activity,
            session_checked_at=self.session.checked_at,
            session_renewing=self.session.renewing,
            session_lost=self.ledger.session_lost,
            offset=self.server_clock.offset,
            elapsed=elapsed,
            stop_time=self.stop_time,
            total_requests=self.ledger.total_requests,
            round_index=len(self.ledger.record.entries),
            round_sent=round_.sent_this_round if round_ else 0,
            inflight=round_.active if round_ else 0,
            sent_rate=sent_rate,
            accepted_rate=accepted_rate,
            target_rate=self.limiter.rate,
            courses=tuple(self.ledger.course_rows()),
            rounds=tuple(self.ledger.round_rows(RECENT_ROUNDS)),
            wins=tuple(self.ledger.selected),
            rehearsal=self.rehearsal,
        )

    async def _closure(self, client: CourseClient, courses: list[Course]) -> None:
        self.ledger.closure(entered=True, resume_at=self.closure.reopens_at())
        try:
            await self.closure.wait(
                client,
                courses[0],
                on_reply=lambda reply: self._handle_reply(reply, courses[0], courses),
                stop_time=self.stop_time,
            )
        finally:
            self.ledger.closure(entered=False)

    def _past_stop_time(self) -> bool:
        return self.stop_time is not None and self.clock.now() >= self.stop_time

    def _handle_reply(
        self,
        reply: Reply,
        course: Course,
        courses: list[Course],
    ) -> None:
        reply = self.ledger.interpret(course, reply)
        already_lost = self.ledger.session_lost
        verdict = self.ledger.record_reply(course, reply)
        self.reporter.note(reply)
        if reply.session_lost and not already_lost:
            LOGGER.warning("%s; stopping the round to sign in.", reply.message)
        if verdict.resolved or verdict.won:
            self.reporter.announce(
                reply, removed=self._remove(course, courses), won=verdict.won
            )
        if verdict.won:
            # Last, and never fatal: a full disk must not cost the news, nor
            # keep the run asking for a seat it already has.
            try:
                self._forget(course)
            except (OSError, ValueError) as exc:
                LOGGER.warning(
                    "Could not take %s off the saved list (%s).", course.name, exc
                )

    def _forget(self, won: Course) -> None:
        """A seat won is a course the next run must not ask for: it leaves
        the list on disk, not just this run's. Only a win -- a spent quota
        or a full course may well be worth asking about tomorrow."""
        kept = [c for c in load_courses(self.paths) if c.payload != won.payload]
        save_courses(self.paths, renumber(kept))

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
        # numbers only need log_interval_seconds.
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
                self.view(elapsed=self.clock.monotonic() - started_at)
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
