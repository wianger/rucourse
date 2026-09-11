from __future__ import annotations

import asyncio
import heapq
import random
from collections.abc import AsyncGenerator, Callable, Coroutine, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, TypeVar, cast

from ruclogin import Voice, gen_semester_codes

from .clock import Clock, ServerClock
from .course import NAME_FIELD, SEMESTER_FIELD, Course
from .courses import load_courses, load_headers, save_courses, save_headers
from .outcome import (
    FULL_ERROR_CODE,
    REJECT_ERROR_CODES,
    SESSION_LOST_PREFIX,
    TRANSPORT_ERROR_PREFIX,
    Outcome,
    SelectionResult,
    classify_result,
)
from .paths import CoursePaths
from .runner import CourseRunner, RunOutcome
from .session import SessionLostError
from .settings import CourseSettings
from .ui import RunDashboard

# An arbitrary but fixed wall-clock origin. Simulated runs must not drift with
# the calendar: a round is placed by minute-of-hour, and a start time that
# changed with the day would make a failure reproduce only on the day it was
# found.
DEFAULT_START = datetime(2026, 9, 10, 12, 0, 0)

T = TypeVar("T")


class FakeClock:
    """A `Clock` in which waiting costs nothing.

    A whole night of rounds is eight hours of mostly sleeping. Simulating it in
    real time would be useless, so `sleep` does not wait: it parks the caller
    and lets the clock jump straight to the earliest deadline anyone is waiting
    on, once every other task has had the chance to park too.

    That "once everyone has parked" is the whole trick, and it holds only while
    every wait in the system goes through this clock. Code that reaches for
    `asyncio.sleep` directly will be jumped over rather than waited for.
    """

    def __init__(self, start: datetime = DEFAULT_START) -> None:
        self._start = start
        self._elapsed = 0.0
        self._waiters: list[tuple[float, int, asyncio.Future[None]]] = []
        self._order = count()

    def now(self) -> datetime:
        return self._start + timedelta(seconds=self._elapsed)

    def monotonic(self) -> float:
        return self._elapsed

    async def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            # Still yield: a zero wait that never gave up control would let a
            # tight loop starve every other task in the run.
            await asyncio.sleep(0)
            return
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        heapq.heappush(
            self._waiters,
            (self._elapsed + seconds, next(self._order), future),
        )
        await future

    @property
    def elapsed(self) -> float:
        return self._elapsed

    def advance(self, seconds: float) -> None:
        """Move the clock forward by hand, waking whatever that reaches."""
        self._elapsed += max(seconds, 0.0)
        self._wake_due()

    def advance_to_next_deadline(self) -> bool:
        """Jump to the earliest pending wait. False when nobody is waiting."""
        self._drop_cancelled()
        if not self._waiters:
            return False
        self._elapsed = max(self._elapsed, self._waiters[0][0])
        self._wake_due()
        return True

    def _drop_cancelled(self) -> None:
        # A cancelled waiter still holds its place at the front of the heap and
        # would otherwise pin the clock to a deadline nobody is waiting for.
        while self._waiters and self._waiters[0][2].cancelled():
            heapq.heappop(self._waiters)

    def _wake_due(self) -> None:
        while self._waiters and self._waiters[0][0] <= self._elapsed:
            _deadline, _order, future = heapq.heappop(self._waiters)
            if not future.done():
                future.set_result(None)

    async def _pump(self, settle_turns: int) -> None:
        """Advance the clock whenever the run has nothing left to do now.

        There is no way to ask asyncio "is any task runnable?", so we approximate
        it: yield a few times, and if the only thing anyone is doing by then is
        waiting on this clock, time may safely move.
        """
        while True:
            for _ in range(settle_turns):
                await asyncio.sleep(0)
            if not self.advance_to_next_deadline():
                await asyncio.sleep(0)

    @asynccontextmanager
    async def running(self, settle_turns: int = 3) -> AsyncGenerator[FakeClock]:
        """Drive the clock for as long as the block runs."""
        pump = asyncio.create_task(self._pump(settle_turns))
        try:
            yield self
        finally:
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)

    async def run(
        self,
        coro: Coroutine[Any, Any, T],
        *,
        settle_turns: int = 3,
    ) -> T:
        """Run one coroutine to completion in simulated time."""
        async with self.running(settle_turns):
            return await coro


@dataclass(frozen=True, slots=True)
class SeatRelease:
    """A seat appearing in a course at a moment on the *server's* clock.

    Server time, not ours, because that is the whole point of the exercise: a
    release lands at a particular second there, and a run whose own clock
    disagrees must still be pointed at it.
    """

    course_name: str
    at: datetime
    seats: int = 1


@dataclass(slots=True)
class RequestRecord:
    """One request, as the academic system saw it."""

    course_name: str
    sent_at: float
    """Local monotonic seconds, from the run's own clock."""
    arrived_at: datetime
    """Server wall-clock time when the request was processed."""
    outcome: Outcome


@dataclass(frozen=True, slots=True)
class Latency:
    """A round trip, in seconds, drawn uniformly between two bounds."""

    low: float = 0.05
    high: float = 0.25

    def draw(self, rng: random.Random) -> float:
        return rng.uniform(self.low, self.high)


# What a healthy round trip to the academic system looks like.
TYPICAL_LATENCY = Latency()


class AcademicSystem:
    """A stand-in for jw.ruc.edu.cn, faithful in the ways that decide a seat.

    It is not a mock of HTTP; it is a model of the three things that have ever
    made a run fail. Its clock disagrees with ours by `skew_seconds`. It takes
    a while to answer. And under load it refuses outright, in the academic
    system's own words -- because a run that mistakes "server busy" for "no
    seats" tunes the wrong setting all night.
    """

    def __init__(
        self,
        clock: Clock,
        *,
        releases: Sequence[SeatRelease] = (),
        skew_seconds: float = 0.0,
        latency: Latency = TYPICAL_LATENCY,
        busy_ratio: float = 0.0,
        undelivered_ratio: float = 0.0,
        quota: int | None = None,
        seed: int = 0,
        is_signed_in: Callable[[], bool] | None = None,
    ) -> None:
        self.clock = clock
        # Who is asking, as far as the academic system knows. None means a
        # session that never expires; a run wires its session's own answer.
        self.is_signed_in = is_signed_in
        self.skew_seconds = skew_seconds
        self.latency = latency
        self.busy_ratio = busy_ratio
        self.undelivered_ratio = undelivered_ratio
        self.quota = quota
        self._rng = random.Random(seed)
        self.releases = {release.course_name: release for release in releases}
        self._taken: dict[str, int] = {}
        self._selected: set[str] = set()
        self.requests: list[RequestRecord] = []

    def server_now(self) -> datetime:
        """The time the academic system believes it is."""
        return self.clock.now() + timedelta(seconds=self.skew_seconds)

    async def select(self, name: str) -> tuple[dict[str, Any], str | None]:
        """Answer one selection request, after the wire has cost what it costs.

        Half the round trip out and half back, so the midpoint the server clock
        reconstructs from the pair really is the moment the request was seen.
        Returns the reply body and the `Date` header, or no header at all when
        nothing ever arrived.
        """
        half = self.latency.draw(self._rng) / 2
        await self.clock.sleep(half)
        if self._rng.random() < self.undelivered_ratio:
            # It never got there, so there is no server time to report and
            # nothing for the server clock to learn from.
            return {"errorCode": f"{TRANSPORT_ERROR_PREFIX}ConnectTimeout"}, None
        arrived_at = self.server_now()
        if self.is_signed_in is not None and not self.is_signed_in():
            # Whatever the request asked, the answer is "who are you": the
            # real system says it with an HTTP 401.
            body: dict[str, Any] = {"errorCode": f"{SESSION_LOST_PREFIX}HTTP 401"}
        else:
            body = self._answer(name, arrived_at)
        await self.clock.sleep(half)
        self.requests.append(
            RequestRecord(
                course_name=name,
                sent_at=self.clock.monotonic() - 2 * half,
                arrived_at=arrived_at,
                outcome=classify_result(name, body).outcome,
            )
        )
        return body, format_datetime(arrived_at.astimezone(UTC), usegmt=True)

    async def ping(self) -> str:
        """Answer an ordinary page request, as a pool warm-up makes.

        It carries a `Date` like every other reply, which is how the first
        round of a run comes to be aimed correctly despite no selection request
        having been sent yet.
        """
        half = self.latency.draw(self._rng) / 2
        await self.clock.sleep(half)
        arrived_at = self.server_now()
        await self.clock.sleep(half)
        return format_datetime(arrived_at.astimezone(UTC), usegmt=True)

    def _answer(self, name: str, arrived_at: datetime) -> dict[str, Any]:
        if self._rng.random() < self.busy_ratio:
            return {"errorCode": self._rng.choice(sorted(REJECT_ERROR_CODES))}
        if name in self._selected:
            return {"errorCode": "eywxt.save.cantXkByCopy.error"}
        if self.quota is not None and len(self._selected) >= self.quota:
            # Seats may well exist; the shared category quota is what is spent.
            return {"errorCode": "eywxt.save.msLimit.error"}
        release = self.releases.get(name)
        if release is None or arrived_at < release.at:
            return {"errorCode": FULL_ERROR_CODE}
        if self._taken.get(name, 0) >= release.seats:
            return {"errorCode": FULL_ERROR_CODE}
        self._taken[name] = self._taken.get(name, 0) + 1
        self._selected.add(name)
        return {"errorCode": "success"}


class SimulatedClient:
    """A `CourseClient` that talks to an `AcademicSystem` instead of a network.

    It feeds the server clock exactly as the real client does, from a `Date`
    header and a pair of local readings. Anything less would leave ADR-0001's
    premise -- that the offset is worth measuring -- untested.
    """

    def __init__(
        self,
        *,
        system: AcademicSystem,
        clock: Clock,
        server_clock: ServerClock,
        settings: CourseSettings,
        handshake_seconds: float = 2.4,
    ) -> None:
        self.system = system
        self.clock = clock
        self.server_clock = server_clock
        self.settings = settings
        self.handshake_seconds = handshake_seconds
        self.warm_ups: list[tuple[float, float]] = []
        self.cookies: dict[str, str] = {}

    async def __aenter__(self) -> SimulatedClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def select(self, name: str, payload: dict[str, Any]) -> SelectionResult:
        del payload
        sent_at = self.server_clock.local_time()
        body, date_header = await self.system.select(name)
        self.server_clock.observe(
            date_header,
            sent_at=sent_at,
            received_at=self.server_clock.local_time(),
        )
        return classify_result(name, body)

    async def warm_up(self) -> int:
        started = self.clock.monotonic()
        # Opening the pool costs a handshake, and the real client deliberately
        # does not time those against the server's clock.
        await self.clock.sleep(self.handshake_seconds)
        await self.system.ping()
        # Then one measured request on a connection that is already open.
        sent_at = self.server_clock.local_time()
        date_header = await self.system.ping()
        self.server_clock.observe(
            date_header,
            sent_at=sent_at,
            received_at=self.server_clock.local_time(),
        )
        self.warm_ups.append((started, self.clock.monotonic()))
        return self.settings.peak_inflight_cap

    def update_cookies(self, cookies: Mapping[str, str]) -> None:
        self.cookies = dict(cookies)


class SimulatedSession:
    """A `SessionKeeper` that answers on the clock instead of over the network.

    A check costs a round trip and is recorded, because "the last check of a
    round outlived the window it was meant to protect" is a bug this has
    already had. An expiry costs a sign-in, which is far longer and is meant
    to: a run that hits one mid-round has genuinely lost that round.
    """

    def __init__(
        self,
        clock: Clock,
        *,
        check_seconds: float = 0.4,
        expires_after: float | None = None,
        reauth_seconds: float = 20.0,
        recovers: bool = True,
    ) -> None:
        self.clock = clock
        self.check_seconds = check_seconds
        self.expires_after = expires_after
        self.reauth_seconds = reauth_seconds
        # Whether anyone is awake to finish the sign-in. False is the
        # unattended case, and the one that used to cost the whole night.
        self.recovers = recovers
        self.checks: list[tuple[float, float]] = []
        self.reauths: list[tuple[float, float]] = []
        self._renewed = False
        self.checked_at: datetime | None = None
        self.renewing = False

    @property
    def reauthentication_seconds(self) -> float:
        return self.reauth_seconds

    async def cookies(self) -> dict[str, str]:
        return {"SESSION": "simulated"}

    def alive(self) -> bool:
        """Whether the academic system would still honour the session now."""
        return not self._expired(self.clock.monotonic())

    async def check(self, client: Any) -> None:
        started = self.clock.monotonic()
        await self.clock.sleep(self.check_seconds)
        self.checks.append((started, self.clock.monotonic()))
        if self._expired(started):
            await self.renew(client)
            return
        self.checked_at = self.clock.now()
        client.update_cookies(await self.cookies())

    async def renew(self, client: Any) -> None:
        renewing = self.clock.monotonic()
        self.renewing = True
        try:
            await self.clock.sleep(self.reauth_seconds)
        finally:
            self.renewing = False
        self.reauths.append((renewing, self.clock.monotonic()))
        if not self.recovers:
            msg = "nobody finished the sign-in"
            raise SessionLostError(msg)
        self._renewed = True
        self.checked_at = self.clock.now()
        client.update_cookies(await self.cookies())

    def _expired(self, at: float) -> bool:
        return (
            self.expires_after is not None
            and not self._renewed
            and at >= self.expires_after
        )


@dataclass(slots=True)
class SimulationReport:
    """Everything a simulated run did, in the terms the invariants are in."""

    settings: CourseSettings
    started_at: datetime
    """Local wall-clock time the run began."""
    outcome: RunOutcome
    """What the run itself reports -- the same object a real night ends with."""
    requests: list[RequestRecord]
    """Every request as the academic system saw it, which the run cannot know."""
    warm_ups: list[tuple[float, float]]
    checks: list[tuple[float, float]]
    reauths: list[tuple[float, float]]
    elapsed: float
    skew_seconds: float

    @property
    def selected(self) -> list[str]:
        return self.outcome.selected

    @property
    def pending(self) -> list[str]:
        return self.outcome.pending

    @property
    def per_course(self) -> list[tuple[str, int, str]]:
        return self.outcome.per_course

    @property
    def wins(self) -> list[str]:
        return self.outcome.wins

    @property
    def record_file(self) -> Path | None:
        return self.outcome.record_file

    def requests_for(self, course_name: str) -> list[RequestRecord]:
        return [record for record in self.requests if record.course_name == course_name]


def simulated_courses(names: Sequence[str]) -> list[Course]:
    """Courses in preference order, in a semester the run will not warn about."""
    semester_code = gen_semester_codes().split(",")[-1]
    return [
        Course.from_payload(
            {NAME_FIELD: name, SEMESTER_FIELD: semester_code},
            position,
        )
        for position, name in enumerate(names)
    ]


async def run_simulation(
    *,
    paths: CoursePaths,
    settings: CourseSettings,
    courses: Sequence[Course],
    clock: FakeClock,
    system: AcademicSystem,
    for_seconds: float,
    headers: Mapping[str, str] | None = None,
    session: SimulatedSession | None = None,
    burst: bool = False,
    handshake_seconds: float = 2.4,
    dashboard: RunDashboard | None = None,
    voice: Voice | None = None,
) -> SimulationReport:
    """Run the real runner, for real rounds, against a fake university.

    Everything above the network is the production object: the same window, the
    same idle, the same pacing, the same round. Only the clock, the session and
    the client are stood in for -- which is the point, because every timing bug
    this code has had lived in how those three interact over hours.
    """
    save_courses(paths, courses)
    # The scratch directory needs the real headers too, or a rehearsal warns
    # about a headers.json the user does in fact have.
    if headers is not None:
        save_headers(paths, headers)
    session = session or SimulatedSession(clock)
    if system.is_signed_in is None:
        system.is_signed_in = session.alive
    clients: list[SimulatedClient] = []

    def client_factory(
        *,
        cookies: Mapping[str, str],
        headers: Mapping[str, str],
        settings: CourseSettings,
        server_clock: ServerClock,
        clock: Clock,
    ) -> Any:
        del cookies, headers
        # Built here, like the real client, around the runner's own server
        # clock -- so the offset it aims by is the one learned from the `Date`
        # headers this run actually received.
        client = SimulatedClient(
            system=system,
            clock=clock,
            server_clock=server_clock,
            settings=settings,
            handshake_seconds=handshake_seconds,
        )
        clients.append(client)
        return client

    started_at = clock.now()
    runner = CourseRunner.create(
        paths=paths,
        settings=settings,
        clock=clock,
        session=cast(Any, session),
        client_factory=client_factory,
        deadline=started_at + timedelta(seconds=for_seconds),
        dashboard=dashboard,
        rehearsal=True,
        voice=voice,
    )
    outcome = await clock.run(runner.run(burst=burst))
    return SimulationReport(
        settings=settings,
        started_at=started_at,
        outcome=outcome,
        requests=system.requests,
        warm_ups=[warm for client in clients for warm in client.warm_ups],
        checks=session.checks,
        reauths=session.reauths,
        elapsed=clock.monotonic(),
        skew_seconds=system.skew_seconds,
    )


@dataclass(frozen=True, slots=True)
class Rehearsal:
    """A night to rehearse: what the two front doors both have to decide
    before `run_simulation` -- whose courses, on what clock, for how long."""

    courses: list[Course]
    captured: bool
    headers: Mapping[str, str] | None
    clock: FakeClock
    for_seconds: float

    @classmethod
    def plan(
        cls,
        paths: CoursePaths,
        settings: CourseSettings,
        *,
        until: datetime | None,
        rounds: int = 3,
    ) -> Rehearsal:
        """The real course list when one has been captured, a demonstration
        pair when none has: a stranger's first useful command needs nothing
        to have worked yet."""
        captured = load_courses(paths)
        clock = FakeClock(datetime.now().replace(microsecond=0))
        for_seconds = (
            (until - clock.now()).total_seconds()
            if until is not None
            else rounds * settings.round_interval_minutes * 60
        )
        return cls(
            courses=captured or demo_courses(),
            captured=bool(captured),
            headers=load_headers(paths) if captured else None,
            clock=clock,
            for_seconds=for_seconds,
        )

    @property
    def describe(self) -> str:
        which = "your captured courses" if self.captured else "a demonstration list"
        return (
            f"Rehearsing {self.for_seconds / 60:.0f} minutes against a fake academic "
            f"system with {which}. Nothing reaches the university."
        )

    async def run(
        self,
        settings: CourseSettings,
        *,
        dashboard: RunDashboard,
        voice: Voice | None = None,
    ) -> SimulationReport:
        """Against a throwaway state directory: the real `courses.json` is
        never written to by a rehearsal."""
        with TemporaryDirectory(prefix="ruccourse-simulate-") as scratch:
            return await run_simulation(
                paths=CoursePaths.create(scratch),
                settings=settings,
                courses=self.courses,
                clock=self.clock,
                system=plausible_system(self.clock, self.courses, settings=settings),
                for_seconds=self.for_seconds,
                headers=self.headers,
                dashboard=dashboard,
                voice=voice,
            )


# What a stranger sees before they have captured anything of their own. Two
# courses, so the preference weighting is visible, in a semester the run will
# not warn about.
DEMO_COURSE_NAMES = ("Demonstration Course A", "Demonstration Course B")


def demo_courses() -> list[Course]:
    return simulated_courses(DEMO_COURSE_NAMES)


def plausible_system(
    clock: FakeClock,
    courses: Sequence[Course],
    *,
    settings: CourseSettings,
    seed: int = 0,
    skew_seconds: float = 1.4,
) -> AcademicSystem:
    """An academic system behaving the way it does on a bad night.

    Deliberately unkind: a clock that disagrees with ours, replies that take
    their time, one request in twenty refused and one in fifty lost. A
    simulation that showed a perfect night would be a demonstration of nothing.

    The seat appears on the mark of the next round -- where the real system
    releases them, and where the Peak is aimed -- so the wait between rounds
    is on screen before the thing it was waiting for happens.
    """
    server_now = clock.now() + timedelta(seconds=skew_seconds)
    interval = settings.round_interval_minutes
    mark = (server_now + timedelta(minutes=interval)).replace(second=0, microsecond=0)
    mark -= timedelta(minutes=mark.minute % interval)
    return AcademicSystem(
        clock,
        releases=[SeatRelease(courses[0].name, mark)],
        skew_seconds=skew_seconds,
        latency=Latency(0.08, 0.4),
        busy_ratio=0.05,
        undelivered_ratio=0.02,
        seed=seed,
    )
