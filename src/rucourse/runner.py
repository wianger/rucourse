import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol

from rich.console import Console
from ruclogin import ConsoleVoice, LoginSession

from .client import CourseClient
from .clock import Clock, ServerClock, SystemClock
from .closure import Closure
from .course import Course, renumber
from .courses import load_courses, load_headers, save_courses
from .interlude import Interlude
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
from .window import Phase, RoundWindow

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
    dropped: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    """(course, why) for courses settled without a seat, so none just vanish."""
    error: str = ""
    """What stopped the run, when something went wrong; empty otherwise."""

    @property
    def dropped_with_reasons(self) -> list[str]:
        """Each dropped course as it is shown: the name, then why."""
        return [f"{name}（{why}）" for name, why in self.dropped]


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
        # Rounds are aimed on the server's clock; the stop time and the screen
        # use this machine's. See ADR-0002.
        self.server_clock = ServerClock(self.clock)
        self.dashboard = dashboard or RunDashboard(
            Console(), enabled=False, clock=self.clock
        )
        self.ledger = Ledger()
        self.reporter = RunReporter(
            ledger=self.ledger,
            dashboard=self.dashboard,
            notifier=Notifier.from_settings(settings),
        )
        self.session = session or SessionKeeper(
            login_session=LoginSession(
                paths=paths.login_paths, voice=ConsoleVoice(self.dashboard.console)
            ),
            dashboard=self.dashboard,
            rounds=lambda: self.ledger.rounds,
            notify=self.reporter.notifier.send,
        )
        self.window = RoundWindow(settings.round_interval_minutes, self.server_clock)
        self.interlude = Interlude(
            window=self.window,
            clock=self.clock,
            session=self.session,
        )
        self.closure = Closure(window=self.window, clock=self.clock)
        self.limiter = RateLimiter(settings.requests_per_second, self.clock)
        self.client_factory = client_factory
        self.stop_time = stop_time
        self.start_time = start_time
        """No Round is aimed before this; Local clock, like the Stop time."""
        self.pending: list[Course] = []
        self._finished = False
        self._stop_reason = "被中断"
        self._error = ""

    async def run(self) -> RunOutcome:
        self.pending = load_courses(self.paths)
        if not self.pending:
            msg = "课程列表是空的，请先运行 `rucourse collect`。"
            raise ValueError(msg)
        # The rest of the list's checks are the pre-flight's, which --force
        # can overrule; repeating them here would not let it.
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
                ) as client:
                    # Until one reply has been read the server's clock is a
                    # guess, and the first wait would be aimed by it.
                    await client.read_clock()
                    await self._rounds(client)
                self._finished = True
                self.dashboard.update(self.view(started_at))
        except Exception as exc:
            # Nobody is watching, so a run that ends on its own says so.
            # The summary below carries the error: one email, not two.
            if isinstance(exc, SessionLostError):
                self._stop_reason = "登录失效，且没能重新登录"
                self._error = str(exc)
            else:
                self._stop_reason = "意外错误"
                self._error = f"运行因错误停止：{exc!r}"
            LOGGER.error(self._error)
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
        while courses and not self.ledger.selection_over:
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
            if self.ledger.selection_over:
                # Nothing can be won until the next selection period opens.
                LOGGER.warning("教务系统回复选课已结束，停止运行。")
                break
            if self.ledger.session_lost:
                # From the round or a Closure probe. See ADR-0005.
                self.ledger.session_lost = False
                await self.session.renew(client)
                if self.session.failed_after is not None:
                    # Still lost: another Round in this Window would only be
                    # refused, and count as one, letting a second sign-in in.
                    while (left := self.window.seconds_left()) > 0:
                        await self.clock.sleep(left)
        self._stop_reason = (
            "教务系统说选课已结束" if self.ledger.selection_over else "每门课都有了结果"
        )

    def outcome(self, elapsed: float) -> RunOutcome:
        return RunOutcome(
            selected=list(self.ledger.selected),
            pending=[course.name for course in self.pending],
            per_course=self.ledger.per_course(),
            requests=self.ledger.total_requests,
            elapsed=elapsed,
            reason=self._stop_reason,
            dropped=list(self.ledger.dropped),
            error=self._error,
        )

    def phase(self) -> Phase:
        if (
            self._finished
            or self.ledger.session_lost
            or self.ledger.selection_over
            or self._past_stop_time()
        ):
            return Phase.FINISHED
        return Phase.INTERLUDE if self.interlude.holding_for else self.window.phase()

    def view(self, started_at: float) -> RunView:
        """Everything the screen shows, taken now."""
        return RunView(
            now=self.clock.now(),
            phase=self.phase(),
            # The mark is on the Server clock; the screen is on ours.
            next_round_at=self.window.mark()
            - timedelta(seconds=self.server_clock.offset),
            closed=self.closure.closed,
            holding_for=self.interlude.holding_for,
            session_checked_at=self.session.checked_at,
            session_renewing=self.session.renewing,
            session_lost=self.ledger.session_lost,
            session_retrying=self.session.failed_after is not None,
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
            # Last, and never fatal: a full disk must not cost the news.
            try:
                self._forget(course)
            except (OSError, ValueError) as exc:
                LOGGER.warning("没能把 %s 从保存的列表里删掉（%s）。", course.name, exc)

    def _forget(self, won: Course) -> None:
        """Drop a won course from the saved list; a spent quota stays, for later."""
        kept = [c for c in load_courses(self.paths) if c.payload != won.payload]
        save_courses(self.paths, renumber(kept))
