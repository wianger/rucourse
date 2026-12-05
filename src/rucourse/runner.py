from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from rich.console import Console
from ruclogin import LoginSession

from .client import CourseClient
from .clock import Clock, ServerClock, SystemClock
from .closure import Closure
from .course import Course, renumber, validate_courses, warn_if_not_current
from .courses import load_courses, load_headers, save_courses
from .interlude import CHECK_BUDGET, CHECK_MARGIN, Interlude
from .ledger import Ledger
from .notify import Notifier
from .outcome import Reply
from .pacing import RateLimiter
from .paths import CoursePaths
from .reporting import RunReporter
from .round import Round
from .session import SessionKeeper, SessionLostError
from .settings import CourseSettings
from .ui import RunDashboard
from .view import RunView
from .window import OPENS_BEFORE_MARK, Phase, RoundWindow

LOGGER = logging.getLogger("rucourse")

REDRAW_SECONDS = 0.5


class ClientFactory(Protocol):
    """How a run gets the client it sends through."""

    def __call__(
        self,
        *,
        cookies: Mapping[str, str],
        headers: Mapping[str, str],
        server_clock: ServerClock,
        clock: Clock,
    ) -> CourseClient: ...


@dataclass(frozen=True, slots=True)
class RunOutcome:
    """What a run has to say for itself when it is over."""

    selected: list[str]
    """Course names won, in the order the news arrived."""
    pending: list[str]
    """Course names still wanted when the run stopped."""
    per_course: list[tuple[str, int, str]]
    """(course, requests, what came back), in the academic system's terms."""
    requests: int
    elapsed: float
    reason: str = "被中断"
    """Why the run stopped, in one phrase."""


class CourseRunner:
    """Runs rounds until the courses, or the time, run out."""

    def __init__(
        self,
        *,
        paths: CoursePaths,
        settings: CourseSettings,
        dashboard: RunDashboard | None = None,
        clock: Clock | None = None,
        session: SessionKeeper | None = None,
        client_factory: ClientFactory = CourseClient,
        stop_time: datetime | None = None,
        start_time: datetime | None = None,
        session_checked: bool = False,
    ) -> None:
        paths.ensure()
        self.session_checked = session_checked
        """The pre-flight has just had the saved session accepted."""
        self.paths = paths
        self.clock: Clock = clock or SystemClock()
        # Two clocks, never interchangeable: rounds are aimed on the server's,
        # while the stop time and everything on screen are on this machine's.
        # See ADR-0002.
        self.server_clock = ServerClock(self.clock)
        self.dashboard = dashboard or RunDashboard(
            Console(), enabled=False, clock=self.clock
        )
        self.session = session or SessionKeeper(
            login_session=LoginSession(
                paths=paths.login_paths, console=self.dashboard.console
            ),
            dashboard=self.dashboard,
        )
        self.window = RoundWindow(settings.round_interval_minutes, self.server_clock)
        self.interlude = Interlude(
            window=self.window,
            clock=self.clock,
            server_clock=self.server_clock,
            session=self.session,
        )
        self.closure = Closure(
            clock=self.clock,
            server_clock=self.server_clock,
            # Room for the session check before the first morning Window.
            ends_early=CHECK_BUDGET + CHECK_MARGIN + OPENS_BEFORE_MARK,
        )
        self.limiter = RateLimiter(settings.requests_per_second, self.clock)
        self.ledger = Ledger()
        self.reporter = RunReporter(
            ledger=self.ledger,
            dashboard=self.dashboard,
            notifier=Notifier.from_settings(settings),
        )
        self.client_factory = client_factory
        self.stop_time = stop_time
        self.start_time = start_time
        """No Round is aimed before this; Local clock, like the Stop time."""
        self.pending: list[Course] = []
        self._finished = False
        self._stop_reason = "被中断"

    async def run(self) -> RunOutcome:
        self.pending = load_courses(self.paths)
        if not self.pending:
            msg = "课程列表是空的，请先运行 `rucourse collect`。"
            raise ValueError(msg)
        validate_courses(self.pending)
        warn_if_not_current(self.pending)
        headers = load_headers(self.paths)
        cookies = await self.session.cookies(checked=self.session_checked)
        started_at = self.clock.monotonic()
        screen = asyncio.create_task(self._keep_drawing(started_at))
        try:
            with self.dashboard:
                async with self.client_factory(
                    cookies=cookies,
                    headers=headers,
                    server_clock=self.server_clock,
                    clock=self.clock,
                ) as client:
                    # Until one reply has been read the server's clock is a
                    # guess, and the first wait would be aimed by it.
                    await client.read_clock()
                    await self._rounds(client)
                self._finished = True
                self.dashboard.update(self.view(started_at))
        except Exception as exc:
            # Whatever it was, nobody is watching: a run that ends on its own
            # has to say so.
            if isinstance(exc, SessionLostError):
                self._stop_reason = "登录失效，且没能重新登录"
                self.reporter.alarm(str(exc))
            else:
                self._stop_reason = "意外错误"
                self.reporter.alarm(f"运行因错误停止：{exc!r}")
            raise
        finally:
            screen.cancel()
            # Here, so an interrupted run still reports where it got to.
            outcome = self.outcome(self.clock.monotonic() - started_at)
            self.reporter.summary(outcome)
        return outcome

    async def _rounds(self, client: CourseClient) -> None:
        """Run rounds until the courses, or the time, run out."""
        courses = self.pending
        round_ = Round(
            client=client,
            limiter=self.limiter,
            phase=self.phase,
            on_reply=self._handle_reply,
        )
        if self.start_time is not None:
            await self.interlude.hold(client, self.start_time, stop_time=self.stop_time)
        while courses:
            await self.interlude.wait(client, stop_time=self.stop_time)
            if self._past_stop_time():
                self._stop_reason = "到了停止时间"
                return
            self.ledger.start_round()
            await round_.run(courses)
            self.reporter.end_round(round_.sent)
            if self.ledger.closed_for_the_night() and courses:
                await self.closure.wait(
                    client,
                    courses[0],
                    on_reply=lambda reply: self._handle_reply(
                        reply, courses[0], courses
                    ),
                    stop_time=self.stop_time,
                )
            if self.ledger.session_lost:
                # From the round, or from the probe that ended a Closure. Every
                # further request would say the same. See ADR-0005.
                self.ledger.session_lost = False
                await self.session.renew(client)
        self._stop_reason = "每门课都有了结果"

    def outcome(self, elapsed: float) -> RunOutcome:
        return RunOutcome(
            selected=list(self.ledger.selected),
            pending=[course.name for course in self.pending],
            per_course=self.ledger.per_course(),
            requests=self.ledger.total_requests,
            elapsed=elapsed,
            reason=self._stop_reason,
        )

    def phase(self) -> Phase:
        if self._finished or self.ledger.session_lost or self._past_stop_time():
            return Phase.FINISHED
        return Phase.INTERLUDE if self.interlude.holding_for else self.window.phase()

    def view(self, started_at: float) -> RunView:
        """Everything the screen shows, taken now."""
        return RunView(
            now=self.clock.now(),
            phase=self.phase(),
            # The mark is on the Server clock; the screen is on ours.
            release_at=self.window.mark() - timedelta(seconds=self.server_clock.offset),
            resume_at=self.closure.resume_at,
            next_probe=self.closure.next_probe,
            holding_for=self.interlude.holding_for,
            session_checked_at=self.session.checked_at,
            session_renewing=self.session.renewing,
            session_lost=self.ledger.session_lost,
            elapsed=self.clock.monotonic() - started_at,
            stop_time=self.stop_time,
            total_requests=self.ledger.total_requests,
            rounds=self.ledger.rounds,
            courses=tuple(self.ledger.courses.values()),
            wins=tuple(self.ledger.selected),
        )

    async def _keep_drawing(self, started_at: float) -> None:
        while True:
            self.dashboard.update(self.view(started_at))
            await self.clock.sleep(REDRAW_SECONDS)

    def _past_stop_time(self) -> bool:
        return self.stop_time is not None and self.clock.now() >= self.stop_time

    def _handle_reply(
        self, reply: Reply, course: Course, courses: list[Course]
    ) -> None:
        reply = self.ledger.interpret(course, reply)
        if reply.session_lost and not self.ledger.session_lost:
            LOGGER.warning("%s；停止本轮，重新登录。", reply.message)
        verdict = self.ledger.record_reply(course, reply)
        self.reporter.note(reply)
        if verdict.resolved or verdict.won:
            removed = course in courses
            if removed:
                courses.remove(course)
            self.reporter.announce(reply, removed=removed, won=verdict.won)
        if verdict.won:
            # Last, and never fatal: a full disk must not cost the news, nor
            # keep the run asking for a seat it already has.
            try:
                self._forget(course)
            except (OSError, ValueError) as exc:
                LOGGER.warning("没能把 %s 从保存的列表里删掉（%s）。", course.name, exc)

    def _forget(self, won: Course) -> None:
        """A seat won is a course the next run must not ask for. Only a win: a
        spent quota may well be worth asking about tomorrow."""
        kept = [c for c in load_courses(self.paths) if c.payload != won.payload]
        save_courses(self.paths, renumber(kept))
