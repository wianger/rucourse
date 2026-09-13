"""Properties of a whole run, over generated conditions.

Every invariant here corresponds to something the tool has actually done wrong
on a real night -- sitting out a round entirely, sending after the window shut,
starting a session check it could not finish, ignoring the stop time. None of
them is reachable by testing a method: they are all statements about hours of
interaction between the window, the idle, the pacer and the round.

The oracle deliberately recomputes the window geometry from the settings rather
than asking `RoundWindow`, so a change to the geometry cannot quietly redefine
the property that is meant to police it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import cast

import pytest
from hypothesis import (
    HealthCheck,
    given,
)
from hypothesis import (
    settings as hypothesis_settings,
)
from hypothesis import (
    strategies as st,
)
from ruccourse.clock import FakeClock
from ruccourse.outcome import Outcome
from ruccourse.paths import CoursePaths
from ruccourse.session import SessionLostError
from ruccourse.settings import CourseSettings
from ruccourse.simulation import (
    AcademicSystem,
    Latency,
    RequestRecord,
    SeatRelease,
    SimulatedSession,
    SimulationReport,
    run_simulation,
    simulated_courses,
)

# The run aims by its *estimate* of the server's clock, which is a median over
# `Date` headers truncated to the second. A second of slack is the measurement
# error, not a licence for the scheduler to be late.
AIM_TOLERANCE = 1.5

ROUNDS_PER_RUN = 3

# Intervals that divide 60, which the settings require because rounds are
# placed by minute-of-hour.
INTERVALS = [2, 3, 4, 5, 6, 10]


@dataclass(slots=True)
class Scenario:
    settings: CourseSettings
    clock: FakeClock
    system: AcademicSystem
    session: SimulatedSession
    course_names: list[str]
    for_seconds: float

    @property
    def period(self) -> int:
        return self.settings.round_interval_minutes * 60


@st.composite
def scenarios(
    draw: st.DrawFn,
    *,
    course_names: Sequence[str] = ("first", "second"),
    weight: float | None = None,
    release_fraction: float | None = None,
    busy: bool = True,
) -> Scenario:
    interval = draw(st.sampled_from(INTERVALS))
    settings = CourseSettings(
        silent=True,
        round_interval_minutes=interval,
        requests_per_second=draw(st.floats(min_value=1.0, max_value=5.0)),
        preference_weight=weight if weight is not None else 1.0,
    )
    # Start anywhere in the period, so a run that only works when it happens to
    # begin during a quiet stretch is caught.
    start = datetime(2026, 9, 10, 20, 0, 0) + timedelta(
        seconds=draw(st.integers(min_value=0, max_value=interval * 60 - 1))
    )
    clock = FakeClock(start)
    low = draw(st.floats(min_value=0.02, max_value=0.4))
    offset = draw(st.floats(min_value=-5.0, max_value=5.0))
    releases: list[SeatRelease] = []
    for_seconds = ROUNDS_PER_RUN * interval * 60
    if release_fraction is not None:
        # In the second window, so the seat lands while the run is between
        # rounds rather than during whatever it was already doing at startup.
        opening = _window_openings(
            settings,
            start + timedelta(seconds=offset),
            start + timedelta(seconds=offset + 2 * interval * 60),
        )[1]
        releases = [
            SeatRelease(
                course_names[0],
                opening
                + timedelta(seconds=release_fraction * settings.round_window_seconds),
            )
        ]
        # The run has to outlive the round the seat appears in, or the property
        # would be about the stop time rather than about winning a seat.
        until_close = (
            opening
            + timedelta(seconds=settings.round_window_seconds)
            - (start + timedelta(seconds=offset))
        ).total_seconds()
        for_seconds = max(for_seconds, until_close + 5)
    system = AcademicSystem(
        clock,
        releases=releases,
        offset_seconds=offset,
        latency=Latency(low, low + draw(st.floats(min_value=0.0, max_value=0.6))),
        busy_ratio=draw(st.floats(min_value=0.0, max_value=0.3)) if busy else 0.0,
        undelivered_ratio=(
            draw(st.floats(min_value=0.0, max_value=0.1)) if busy else 0.0
        ),
        seed=draw(st.integers(min_value=0, max_value=2**16)),
    )
    return Scenario(
        settings=settings,
        clock=clock,
        system=system,
        session=SimulatedSession(
            clock,
            check_seconds=draw(st.floats(min_value=0.05, max_value=2.0)),
        ),
        course_names=list(course_names),
        for_seconds=for_seconds,
    )


async def _run(scenario: Scenario, tmp_path: Path) -> SimulationReport:
    return await run_simulation(
        paths=CoursePaths.create(tmp_path),
        settings=scenario.settings,
        courses=simulated_courses(scenario.course_names),
        clock=scenario.clock,
        system=scenario.system,
        session=scenario.session,
        for_seconds=scenario.for_seconds,
    )


# --- the oracle: window geometry, recomputed from the settings ----------------


def _window_openings(
    settings: CourseSettings,
    first: datetime,
    last: datetime,
) -> list[datetime]:
    """Every window opening in [first, last], on the server's clock."""
    period = timedelta(minutes=settings.round_interval_minutes)
    mark = first.replace(second=0, microsecond=0)
    mark -= timedelta(minutes=mark.minute % settings.round_interval_minutes)
    openings: list[datetime] = []
    while mark <= last + period:
        opening = mark - timedelta(seconds=settings.round_lead_seconds)
        if first <= opening <= last:
            openings.append(opening)
        mark += period
    return openings


def _seconds_into_window(settings: CourseSettings, moment: datetime) -> float:
    """Seconds since the window opened, negative just before it does.

    Signed, because an aim that is a fraction early and one that is a fraction
    late are the same measurement error, and a plain modulo reports the early
    one as a whole period late.
    """
    into_period = (
        (moment.minute % settings.round_interval_minutes) * 60
        + moment.second
        + moment.microsecond / 1_000_000
    )
    period = settings.round_interval_minutes * 60
    into = (into_period + settings.round_lead_seconds) % period
    return into - period if into > period / 2 else into


def _launched_at(report: SimulationReport, record: RequestRecord) -> datetime:
    """When the request was launched, on the server's true clock."""
    return (
        report.started_at
        + timedelta(seconds=record.sent_at)
        + timedelta(seconds=report.offset_seconds)
    )


def _server_time(report: SimulationReport, local_elapsed: float) -> datetime:
    return (
        report.started_at
        + timedelta(seconds=local_elapsed)
        + timedelta(seconds=report.offset_seconds)
    )


def _next_opening(report: SimulationReport, after: datetime) -> datetime:
    openings = _window_openings(
        report.settings,
        after,
        after + timedelta(minutes=report.settings.round_interval_minutes + 1),
    )
    return openings[0]


PROPERTY = hypothesis_settings(
    max_examples=60,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)


@PROPERTY
@given(scenario=scenarios())
async def test_every_round_sends_at_least_one_request(
    scenario: Scenario,
    tmp_path: Path,
) -> None:
    """A run that sits out a round is the failure that costs a whole night.

    It has happened twice: once when the idle overshot the opening and landed
    in a fresh wait, and once when a slow request was not charged to the wait.
    Both times the run looked perfectly healthy from the outside.
    """
    report = await _run(scenario, tmp_path)
    first = _server_time(report, 0)
    last = _server_time(report, report.elapsed)

    for opening in _window_openings(report.settings, first, last):
        close = opening + timedelta(seconds=report.settings.round_window_seconds)
        if close > last:
            # The stop time cut this one short; it is not owed any requests.
            continue
        landed = [
            record
            for record in report.requests
            if opening <= record.arrived_at <= close
        ]
        assert landed, f"no request in the window opening at {opening}"


@PROPERTY
@given(scenario=scenarios())
async def test_no_request_is_launched_after_the_window_closes(
    scenario: Scenario,
    tmp_path: Path,
) -> None:
    """Requests used to escape a closed window via the pacer or a busy slot."""
    report = await _run(scenario, tmp_path)

    for record in report.requests:
        into = _seconds_into_window(report.settings, _launched_at(report, record))
        assert (
            -AIM_TOLERANCE
            <= into
            <= (report.settings.round_window_seconds + AIM_TOLERANCE)
        ), (
            f"{record.course_name} launched {into:.2f}s into a "
            f"{report.settings.round_window_seconds}s window"
        )


@PROPERTY
@given(scenario=scenarios())
async def test_a_session_check_is_never_started_unless_it_can_finish(
    scenario: Scenario,
    tmp_path: Path,
) -> None:
    """A check runs to its own timeout, and the tail of the wait is reserved.

    The last check of a round used to outlast the window it was protecting.
    """
    report = await _run(scenario, tmp_path)
    budget = report.settings.session_check_timeout_seconds

    for started, _ended in report.checks:
        at = _server_time(report, started)
        opening = _next_opening(report, at)
        assert at + timedelta(seconds=budget) <= opening + timedelta(
            seconds=AIM_TOLERANCE
        ), f"a check starting at {at} could have run past {opening}"


@PROPERTY
@given(scenario=scenarios())
async def test_the_pool_is_warm_before_the_window_opens(
    scenario: Scenario,
    tmp_path: Path,
) -> None:
    """A cold pool spends the first seconds of a round on handshakes."""
    report = await _run(scenario, tmp_path)
    # The first warm-up happens at startup, before any round is being waited
    # for: its job is to open the pool and hand the server clock its first
    # honest `Date`. Only the ones an Interlude schedules are aimed at a window.
    assert len(report.warm_ups) > 1, "no round had its pool warmed"

    for started, ended in report.warm_ups[1:]:
        opening = _next_opening(report, _server_time(report, started))
        finished = _server_time(report, ended)
        assert finished <= opening + timedelta(seconds=AIM_TOLERANCE)


@PROPERTY
@given(scenario=scenarios())
async def test_the_stop_time_is_honoured(
    scenario: Scenario,
    tmp_path: Path,
) -> None:
    """`--until 08:00` means 08:00, not the end of one more interval."""
    report = await _run(scenario, tmp_path)
    # Only the drain of whatever was already in flight may overrun.
    slack = scenario.system.latency.high + AIM_TOLERANCE
    assert report.elapsed <= scenario.for_seconds + slack


@PROPERTY
@given(scenario=scenarios())
async def test_a_resolved_course_is_left_alone(
    scenario: Scenario,
    tmp_path: Path,
) -> None:
    """Only requests already in flight may arrive after a course is settled."""
    report = await _run(scenario, tmp_path)
    late = [
        record for record in report.requests if record.outcome is Outcome.ALREADY_TAKEN
    ]
    assert len(late) <= report.settings.peak_inflight_cap


@PROPERTY
@given(
    scenario=scenarios(
        course_names=("wanted",),
        release_fraction=0.25,
    )
)
async def test_a_seat_released_mid_round_is_won_in_that_round(
    scenario: Scenario,
    tmp_path: Path,
) -> None:
    """The only thing the tool is for.

    Aiming, pacing and warming are all in service of this, and none of them can
    be said to work unless a seat that appears at a given second on the
    server's clock is actually taken before the round it appeared in is over.
    """
    release = scenario.system.releases["wanted"]
    report = await _run(scenario, tmp_path)

    assert report.selected == ["wanted"], (
        f"seat released at {release.at} was not taken; run started "
        f"{report.started_at} (offset {report.offset_seconds:.2f}s), ran for "
        f"{report.elapsed:.1f}s of {scenario.for_seconds:.1f}s, sent "
        f"{len(report.requests)} requests, last arriving "
        f"{report.requests[-1].arrived_at if report.requests else None}"
    )
    won = [record for record in report.requests if record.outcome is Outcome.SELECTED]
    assert len(won) == 1
    close = (
        release.at
        + timedelta(seconds=report.settings.round_window_seconds)
        - timedelta(seconds=_seconds_into_window(report.settings, release.at))
    )
    assert release.at <= won[0].arrived_at <= close, (
        "the seat was won, but not in the round it was released in"
    )


@PROPERTY
@given(
    weight=st.floats(min_value=0.4, max_value=1.0),
    data=st.data(),
)
async def test_requests_are_shared_by_preference_position(
    weight: float,
    data: st.DataObject,
    tmp_path: Path,
) -> None:
    """A lower choice must be asked for less often than a higher one.

    The category quota is shared, so winning a third choice can spend the quota
    the first needed. `preference_weight` is how that risk is traded off, and it
    only means anything if the share really follows it.
    """
    scenario = data.draw(
        scenarios(
            course_names=("first", "second", "third"),
            weight=weight,
            # Undelivered requests never reach the system to be counted, and a
            # share is a statement about what was asked for.
            busy=False,
        )
    )
    report = await _run(scenario, tmp_path)
    counts = [len(report.requests_for(name)) for name in scenario.course_names]

    assert counts[0] > 0
    for position, count in enumerate(counts[1:], start=1):
        expected = counts[0] * weight**position
        assert count == pytest.approx(expected, rel=0.2, abs=2), (
            f"position {position} got {count} requests, expected about "
            f"{expected:.1f} at weight {weight}"
        )


@PROPERTY
@given(scenario=scenarios(course_names=("wanted",)))
async def test_a_session_nobody_can_restore_stops_the_run(
    scenario: Scenario,
    tmp_path: Path,
) -> None:
    """A run that cannot win must stop, not go quiet.

    Measured before this was fixed: with the session dead halfway through a
    two-hour night and nobody at the keyboard, eighteen of the eighteen
    remaining rounds sent nothing at all, while the run went on retrying the
    sign-in every ten seconds and looking perfectly healthy.
    """
    died_at = scenario.for_seconds / 3
    scenario.session = SimulatedSession(
        scenario.clock,
        check_seconds=0.4,
        expires_after=died_at,
        reauth_seconds=5.0,
        recovers=False,
    )

    with pytest.raises(BaseException) as caught:  # noqa: PT011
        await _run(scenario, tmp_path)

    assert _contains_session_loss(caught.value), caught.value
    # And it stopped there, rather than running out the night in silence.
    assert scenario.clock.monotonic() < scenario.for_seconds


def _contains_session_loss(error: BaseException) -> bool:
    """A TaskGroup wraps whatever the run raised, so look inside."""
    if isinstance(error, SessionLostError):
        return True
    if isinstance(error, BaseExceptionGroup):
        group = cast(BaseExceptionGroup[BaseException], error)
        return any(_contains_session_loss(nested) for nested in group.exceptions)
    return False


@PROPERTY
@given(scenario=scenarios(course_names=("wanted",)))
async def test_a_session_that_can_be_renewed_costs_no_rounds(
    scenario: Scenario,
    tmp_path: Path,
) -> None:
    """An expiry a run can recover from must not cost it a round.

    This is the whole point of signing in automatically: the sign-in takes
    seconds rather than the five minutes it takes to fetch a human, and five
    minutes is longer than a round.
    """
    scenario.session = SimulatedSession(
        scenario.clock,
        check_seconds=0.4,
        expires_after=scenario.for_seconds / 3,
        reauth_seconds=20.0,
        recovers=True,
    )
    report = await _run(scenario, tmp_path)

    assert report.reauths, "the session never expired, so nothing was proved"
    first = _server_time(report, 0)
    last = _server_time(report, report.elapsed)
    for opening in _window_openings(report.settings, first, last):
        close = opening + timedelta(seconds=report.settings.round_window_seconds)
        if close > last:
            continue
        landed = [r for r in report.requests if opening <= r.arrived_at <= close]
        assert landed, f"the round opening at {opening} sent nothing"
