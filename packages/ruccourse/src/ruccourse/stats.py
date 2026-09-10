from __future__ import annotations

from dataclasses import dataclass, field
from timeit import default_timer as timer

from .outcome import SelectionResult


def _no_names() -> set[str]:
    return set()


def _no_totals() -> dict[str, CourseCounter]:
    return {}


@dataclass(slots=True)
class CourseCounter:
    total: int = 0
    unproductive: int = 0


@dataclass(slots=True)
class RunStats:
    """Local, in-memory counters. Nothing here ever leaves the machine."""

    started_at: float = field(default_factory=timer)
    total_requests: int = 0
    interval_requests: int = 0
    interval_unproductive: int = 0
    interval_undelivered: int = 0
    course_info: dict[str, CourseCounter] = field(default_factory=lambda: {})
    resolved: set[str] = field(default_factory=_no_names)
    # Cumulative, never reset between rounds -- what the dashboard shows.
    course_totals: dict[str, CourseCounter] = field(default_factory=_no_totals)
    last_status: dict[str, str] = field(default_factory=lambda: {})

    def reset_interval(self, course_names: list[str]) -> None:
        self.started_at = timer()
        self.interval_requests = 0
        self.interval_unproductive = 0
        self.interval_undelivered = 0
        self.course_info = {name: CourseCounter() for name in course_names}

    def record(self, result: SelectionResult) -> None:
        self.total_requests += 1
        total = self.course_totals.setdefault(result.course_name, CourseCounter())
        total.total += 1
        if result.unproductive:
            total.unproductive += 1
        if result.course_name in self.resolved:
            # A reply for a course that was already done is not part of the work
            # this interval is doing; counting it pads the rate denominators and
            # resurrects the course in course_info, where rates() would then
            # report on something we stopped requesting. Its status is settled
            # too -- a late "no seats" must not relabel a course we won.
            self.course_info.pop(result.course_name, None)
            return
        self.last_status[result.course_name] = result.status
        self.interval_requests += 1
        if result.resolved:
            self.resolved.add(result.course_name)
            self.course_info.pop(result.course_name, None)
            return
        counter = self.course_info.setdefault(result.course_name, CourseCounter())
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
