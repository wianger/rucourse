from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from timeit import default_timer as timer

from .course import Course
from .outcome import SelectionResult


def _no_positions() -> set[int]:
    return set()


def _no_counters() -> dict[int, CourseCounter]:
    return {}


@dataclass(slots=True)
class CourseCounter:
    name: str
    total: int = 0
    unproductive: int = 0


@dataclass(slots=True)
class RunStats:
    """Local, in-memory counters. Nothing here ever leaves the machine.

    Keyed by preference position, never by name. Two sections of one course
    carry the same ``ktmc_name``, and keying by it merged their rows: they
    shared a counter, shared a status, and -- the part that actually lost
    seats -- shared the resolved set, so winning one made every reply for the
    other look like a late duplicate and get dropped.
    """

    started_at: float = field(default_factory=timer)
    total_requests: int = 0
    interval_requests: int = 0
    interval_unproductive: int = 0
    interval_undelivered: int = 0
    course_info: dict[int, CourseCounter] = field(default_factory=_no_counters)
    resolved: set[int] = field(default_factory=_no_positions)
    # Cumulative, never reset between rounds -- what the dashboard shows.
    course_totals: dict[int, CourseCounter] = field(default_factory=_no_counters)
    last_status: dict[int, str] = field(default_factory=lambda: {})

    def reset_interval(self, courses: Sequence[Course]) -> None:
        self.started_at = timer()
        self.interval_requests = 0
        self.interval_unproductive = 0
        self.interval_undelivered = 0
        self.course_info = {
            course.position: CourseCounter(course.name) for course in courses
        }

    def record(self, course: Course, result: SelectionResult) -> None:
        position = course.position
        self.total_requests += 1
        total = self.course_totals.setdefault(position, CourseCounter(course.name))
        total.total += 1
        if result.unproductive:
            total.unproductive += 1
        if position in self.resolved:
            # A reply for a course that was already done is not part of the work
            # this interval is doing; counting it pads the rate denominators and
            # resurrects the course in course_info, where rates() would then
            # report on something we stopped requesting. Its status is settled
            # too -- a late "no seats" must not relabel a course we won.
            self.course_info.pop(position, None)
            return
        self.last_status[position] = result.status
        self.interval_requests += 1
        if result.resolved:
            self.resolved.add(position)
            self.course_info.pop(position, None)
            return
        counter = self.course_info.setdefault(position, CourseCounter(course.name))
        counter.total += 1
        if result.unproductive:
            self.interval_unproductive += 1
            counter.unproductive += 1
            if result.undelivered:
                self.interval_undelivered += 1

    def rates(self) -> tuple[float, float, float, float]:
        """Return (requests/s, accepted/s, unproductive ratio, slowest course/s)."""
        elapsed = max(timer() - self.started_at, 0.001)
        reqs = self.interval_requests / elapsed
        true_reqs = (self.interval_requests - self.interval_unproductive) / elapsed
        unproductive_ratio = (
            self.interval_unproductive / self.interval_requests
            if self.interval_requests
            else 0
        )
        worst_reqs = float("inf")
        for counter in self.course_info.values():
            if counter.total:
                worst_reqs = min(
                    worst_reqs,
                    (counter.total - counter.unproductive) / elapsed,
                )
        return reqs, true_reqs, unproductive_ratio, worst_reqs
