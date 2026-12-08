from collections import Counter
from dataclasses import dataclass, field, replace

from .closure import is_not_found
from .course import Course
from .outcome import Outcome, Reply, describe_replies

# Below this many replies in a round, a pattern is noise. One "not found" is
# not a closed system.
ENOUGH_TO_JUDGE = 5


@dataclass(frozen=True, slots=True)
class Verdict:
    """What the ledger made of one reply, for the runner to act on."""

    resolved: bool
    """The course needs no more requests."""
    won: bool
    """A seat was taken -- and this is the first the run has heard of it."""


@dataclass(slots=True)
class CourseTally:
    """Every reply for one course, by what it said."""

    position: int
    name: str
    outcomes: Counter[Outcome] = field(default_factory=Counter[Outcome])
    last_reply: str = ""
    resolved: bool = False
    won: bool = False
    settled_by: str = ""
    """What the reply that settled it said, in the system's terms."""


class Ledger:
    """The one account of what a run has been told; each reply is entered once."""

    def __init__(self) -> None:
        self.courses: dict[int, CourseTally] = {}
        """By preference position: two sections of a course can share a name."""
        self.selected: list[str] = []
        """Course names won, in the order the news arrived."""
        self.session_lost = False
        """A reply has proved the session gone since the last renewal."""
        self.selection_over = False
        """A reply has said the selection period is over; the run stops."""
        self.rounds = 0
        self._round: Counter[Outcome] = Counter()
        self._round_not_found = 0
        self._unanswered: set[int] = set()
        """Courses with a request whose answer was lost on the way back."""

    def expect(self, courses: list[Course]) -> None:
        """A row for every course from the start, in preference order."""
        for course in courses:
            self.courses.setdefault(
                course.position, CourseTally(course.position, course.name)
            )

    def start_round(self) -> None:
        self.rounds += 1
        self._round.clear()
        self._round_not_found = 0

    def interpret(self, course: Course, reply: Reply) -> Reply:
        """The reply, or the win it gives away.

        When the answer to a winning request is lost, the next one says
        "already taken", and the seat is ours all the same.
        """
        if reply.unanswered:
            self._unanswered.add(course.position)
        if (
            reply.outcome is Outcome.ALREADY_TAKEN
            and course.position in self._unanswered
            and course.name not in self.selected
        ):
            return replace(
                reply,
                outcome=Outcome.SELECTED,
                message=f"选上了 {course.name}（第一次的回复丢失了）",
                status="选上",
            )
        return reply

    def record_reply(self, course: Course, reply: Reply) -> Verdict:
        self._round[reply.outcome] += 1
        self._round_not_found += is_not_found(reply)
        self.session_lost = self.session_lost or reply.session_lost
        self.selection_over = self.selection_over or reply.selection_over
        tally = self.courses.setdefault(
            course.position, CourseTally(course.position, course.name)
        )
        tally.outcomes[reply.outcome] += 1
        # Several requests for a course are in flight at once, so replies keep
        # arriving after it is settled. They count, and change nothing.
        resolved = reply.resolved and not tally.resolved
        if not tally.resolved:
            tally.last_reply = reply.status
            tally.resolved = reply.resolved
            if resolved:
                tally.settled_by = reply.status
        # A win is announced whoever got here first: "already taken" can
        # overtake the success that caused it.
        # Per Course, not per name: two sections of one course can both be listed.
        won = reply.selected and not tally.won
        tally.won = tally.won or reply.selected
        if won:
            self.selected.append(course.name)
            tally.last_reply = reply.status
        return Verdict(resolved=resolved, won=won)

    def closed_for_the_night(self) -> bool:
        """A whole Round of "not found" -- enough of one to be sure."""
        replies = self._round.total()
        return replies >= ENOUGH_TO_JUDGE and self._round_not_found == replies

    @property
    def dropped(self) -> list[tuple[str, str]]:
        """(course, why) for courses settled and never won.

        Worked out from the final tallies, not as replies arrive: "already
        taken" can overtake the success that caused it, and the course was
        won all the same.
        """
        return [
            (tally.name, tally.settled_by)
            for tally in self.courses.values()
            if tally.resolved and not tally.won
        ]

    @property
    def total_requests(self) -> int:
        return sum(tally.outcomes.total() for tally in self.courses.values())

    def round_breakdown(self) -> str:
        return describe_replies(self._round)

    def per_course(self) -> list[tuple[str, int, str]]:
        """(course, requests, what came back), in the academic system's terms."""
        return [
            (tally.name, tally.outcomes.total(), describe_replies(tally.outcomes))
            for tally in self.courses.values()
        ]
