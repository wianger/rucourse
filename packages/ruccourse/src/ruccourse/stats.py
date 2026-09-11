from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from .clock import Clock, SystemClock
from .course import Course
from .outcome import Outcome, SelectionResult


def _no_positions() -> set[int]:
    return set()


def _no_counters() -> dict[int, CourseCounter]:
    return {}


def _no_statuses() -> dict[int, str]:
    return {}


def _no_outcomes() -> Counter[Outcome]:
    return Counter()


@dataclass(slots=True)
class CourseCounter:
    name: str
    total: int = 0
    unproductive: int = 0
    outcomes: Counter[Outcome] = field(default_factory=_no_outcomes)
    """Every reply, by what it actually said.

    The unproductive count alone cannot tell a refusal from a request that
    never arrived, and those two send the reader to fix completely different
    things -- so the run cannot report what it was told without keeping this.
    """

    def summarise(self) -> str:
        """The night, in the academic system's own terms.

        Ordered by how often each answer came back, because the common one is
        the story and the rare one is the footnote.
        """
        if not self.outcomes:
            return "no replies"
        return ", ".join(
            f"{count} {outcome.value}" for outcome, count in self.outcomes.most_common()
        )


@dataclass(slots=True)
class RunTotals:
    """What survives the whole run. Local, in memory; none of it leaves here.

    Keyed by preference position, never by name: two sections of one course
    carry the same ``ktmc_name``, and keying by it merged their rows.

    This also owns ``resolved``, which is what makes the late-reply rule
    enforceable rather than remembered. Several requests for one course are in
    flight at once, so replies keep arriving after it is settled; ``record``
    refuses them itself and tells the caller, instead of trusting every caller
    to check first.
    """

    total_requests: int = 0
    resolved: set[int] = field(default_factory=_no_positions)
    course_totals: dict[int, CourseCounter] = field(default_factory=_no_counters)
    last_status: dict[int, str] = field(default_factory=_no_statuses)

    def record(self, course: Course, result: SelectionResult) -> bool:
        """Count one reply. False if the course was already settled.

        A late reply still belongs in the cumulative request count -- it was a
        request, and it did happen -- but it must not touch the status, or the
        table ends the run showing "no seats" for a course you won.
        """
        position = course.position
        self.total_requests += 1
        total = self.course_totals.setdefault(position, CourseCounter(course.name))
        total.total += 1
        total.outcomes[result.outcome] += 1
        if result.unproductive:
            total.unproductive += 1
        if position in self.resolved:
            return False
        self.last_status[position] = result.status
        if result.resolved:
            self.resolved.add(position)
        return True


@dataclass(slots=True)
class RoundStats:
    """Counters for the round in progress, thrown away when it ends.

    Everything here answers one question: is this round getting through? The
    rates it reports drive the loss warning and the optional rate control, and
    both want the current round only -- an average over the whole night would
    take an hour to notice that tonight's round is failing.
    """

    requests: int = 0
    unproductive: int = 0
    undelivered: int = 0
    course_info: dict[int, CourseCounter] = field(default_factory=_no_counters)
    clock: Clock = field(default_factory=SystemClock)
    # A dataclass field cannot default from another field, and the start of the
    # round must be read from *this* round's clock. The sentinel says "not set
    # yet"; a monotonic reading is never negative.
    started_at: float = -1.0

    def __post_init__(self) -> None:
        if self.started_at < 0:
            self.started_at = self.clock.monotonic()

    @classmethod
    def for_courses(
        cls,
        courses: Sequence[Course],
        clock: Clock | None = None,
    ) -> RoundStats:
        return cls(
            course_info={
                course.position: CourseCounter(course.name) for course in courses
            },
            clock=clock or SystemClock(),
        )

    def record(self, course: Course, result: SelectionResult, *, live: bool) -> None:
        position = course.position
        if not live:
            # A reply for a course that is already settled is not part of the
            # work this round is doing; counting it pads the rate denominators
            # and resurrects the course here, where rates() would then report
            # on something we stopped requesting.
            self.course_info.pop(position, None)
            return
        self.requests += 1
        if result.resolved:
            self.course_info.pop(position, None)
            return
        counter = self.course_info.setdefault(position, CourseCounter(course.name))
        counter.total += 1
        if result.unproductive:
            self.unproductive += 1
            counter.unproductive += 1
            if result.undelivered:
                self.undelivered += 1

    def rates(self) -> tuple[float, float, float, float]:
        """Return (requests/s, accepted/s, unproductive ratio, slowest course/s)."""
        elapsed = max(self.clock.monotonic() - self.started_at, 0.001)
        reqs = self.requests / elapsed
        true_reqs = (self.requests - self.unproductive) / elapsed
        unproductive_ratio = self.unproductive / self.requests if self.requests else 0
        worst_reqs = float("inf")
        for counter in self.course_info.values():
            if counter.total:
                worst_reqs = min(
                    worst_reqs,
                    (counter.total - counter.unproductive) / elapsed,
                )
        return reqs, true_reqs, unproductive_ratio, worst_reqs


@dataclass(slots=True)
class RunStats:
    """The two lifetimes side by side: this round, and the run so far."""

    totals: RunTotals = field(default_factory=RunTotals)
    clock: Clock = field(default_factory=SystemClock)
    # Derived, never passed in: it is replaced at the start of every round, and
    # it must share this object's clock or the two lifetimes would report rates
    # from two different timelines.
    current_round: RoundStats = field(init=False)

    def __post_init__(self) -> None:
        self.current_round = RoundStats.for_courses((), self.clock)

    def start_round(self, courses: Sequence[Course]) -> None:
        self.current_round = RoundStats.for_courses(courses, self.clock)

    def record(self, course: Course, result: SelectionResult) -> bool:
        """Count one reply in both lifetimes. False if the course was already
        settled -- the ledger's cue that this reply changes nothing."""
        live = self.totals.record(course, result)
        self.current_round.record(course, result, live=live)
        return live

    def rates(self) -> tuple[float, float, float, float]:
        return self.current_round.rates()
