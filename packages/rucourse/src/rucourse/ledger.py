from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from .clock import Clock, ServerClock, SystemClock
from .closure import is_not_found
from .course import Course
from .outcome import Outcome, Reply, describe_replies
from .record import RoundEntry, RunRecord
from .tally import Tally
from .view import CourseRow, RoundRow

# Below this many replies in a round, a pattern is noise. One "not found" is
# not a closed system; one refusal is not a refusal rate.
ENOUGH_TO_JUDGE = 5


@dataclass(frozen=True, slots=True)
class Verdict:
    """What the ledger made of one reply, for the runner to act on."""

    resolved: bool
    """The course needs no more requests."""
    won: bool
    """A seat was taken -- and this is the first the run has heard of it."""


class Ledger:
    """The one account of what a run has been told.

    Every reply is entered here exactly once, and everything that follows from
    replies is answered here: the rates a round is running at, the totals the
    summary reads, the round record on disk, whether a course is settled,
    whether the session is gone, whether the system has closed for the night.
    Four observers used to receive each reply in lockstep from the runner,
    and the rules about late replies and closed nights lived in whichever of
    them happened to need them first.
    """

    def __init__(
        self,
        *,
        clock: Clock | None = None,
        server_clock: ServerClock | None = None,
        record_path: Path | None = None,
    ) -> None:
        self.clock: Clock = clock or SystemClock()
        self.server_clock = server_clock or ServerClock(self.clock)
        self.tally = Tally(clock=self.clock)
        """Rates and totals; the dashboard and the reporter read these."""
        self.record = RunRecord(
            path=record_path, clock=self.clock, server_clock=self.server_clock
        )
        self.selected: list[str] = []
        """Course names won, in the order the news arrived."""
        self._unanswered: set[int] = set()
        """Courses with a request whose answer was lost on the way back."""
        self._session_lost = False
        self._round_replies = 0
        self._round_not_found = 0

    @property
    def record_file(self) -> Path | None:
        return self.record.path

    def start_round(self, courses: Sequence[Course], *, mark: datetime | None) -> None:
        """A Round is about to send: aimed at *mark*, or at nothing for a Burst."""
        self.tally.start_round(courses)
        self.record.start_round(mark=mark)
        self._round_replies = 0
        self._round_not_found = 0

    def interpret(self, course: Course, reply: Reply) -> Reply:
        """The reply, or the win it gives away.

        When the answer to a winning request is lost, the next one says
        "already taken" -- and the course used to be dropped as one that was
        never ours to win, without a word to anybody.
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
                message=f"Selected {course.name} (the first reply was lost)",
                status="selected",
            )
        return reply

    def record_reply(self, course: Course, reply: Reply) -> Verdict:
        live = self.tally.record(course, reply)
        self.record.record(course, reply)
        self._round_replies += 1
        if is_not_found(reply):
            self._round_not_found += 1
        if reply.session_lost:
            self._session_lost = True
        # A win is announced whoever got here first, even a late one. The
        # academic system answers a second request with "already taken" once
        # the first has committed, and that reply can overtake the success
        # that caused it -- which used to end the night with the won course
        # reported as merely already taken, and no chime.
        won = reply.selected and course.name not in self.selected
        if won:
            self.selected.append(course.name)
        return Verdict(resolved=bool(live and reply.resolved), won=bool(won))

    def end_round(self, *, sent: int, peak_sent: int, peak_inflight: int) -> None:
        self.record.end_round(
            sent=sent, peak_sent=peak_sent, peak_inflight=peak_inflight
        )

    @property
    def session_lost(self) -> bool:
        """A reply has proved the session gone since the last renewal."""
        return self._session_lost

    def session_renewed(self) -> None:
        self._session_lost = False

    def closed_for_the_night(self) -> bool:
        """A whole Round of "not found" -- enough of one to be sure."""
        return (
            self._round_replies >= ENOUGH_TO_JUDGE
            and self._round_not_found == self._round_replies
        )

    def closure(self, *, entered: bool, resume_at: datetime | None = None) -> None:
        self.record.closure(entered=entered, resume_at=resume_at)

    def rates(self) -> tuple[float, float, float, float]:
        return self.tally.rates()

    @property
    def total_requests(self) -> int:
        return self.tally.totals.total_requests

    def per_course(self) -> list[tuple[str, int, str]]:
        """(course, requests, what came back), in the academic system's terms."""
        return [
            (counter.name, counter.total, counter.summarise())
            for counter in self.tally.totals.course_totals.values()
        ]

    def wins(self) -> list[str]:
        return self.record.describe_wins()

    def course_rows(self) -> list[CourseRow]:
        """Every Course the run has asked about, as the screen shows it."""
        totals = self.tally.totals
        return [
            CourseRow(
                # Counted from 1 on screen, as `courses list` counts it.
                position=position + 1,
                name=counter.name,
                sent=counter.total,
                no_seats=counter.outcomes[Outcome.NO_SEATS],
                refused=counter.outcomes[Outcome.REFUSED],
                undelivered=counter.outcomes[Outcome.UNDELIVERED],
                last_reply=totals.last_status.get(position, ""),
                resolved=position in totals.resolved,
                selected=counter.outcomes[Outcome.SELECTED] > 0,
            )
            for position, counter in totals.course_totals.items()
        ]

    def round_rows(self, recent: int) -> list[RoundRow]:
        """The last *recent* finished Rounds, newest first."""
        finished = [entry for entry in self.record.entries if entry.closed_local]
        return [self.round_row(entry) for entry in reversed(finished[-recent:])]

    @staticmethod
    def round_row(entry: RoundEntry) -> RoundRow:
        return RoundRow(
            index=entry.index,
            opened_at=entry.opened_local,
            mark=entry.mark,
            sent=entry.sent,
            peak_sent=entry.peak_sent,
            best_latency=min(entry.latencies) if entry.latencies else None,
            first_notable=entry.first_notable,
            won=entry.won,
            breakdown=describe_replies(entry.outcomes),
        )

    def last_round(self) -> RoundRow | None:
        """The Round that just ended, for the line it leaves behind."""
        for entry in reversed(self.record.entries):
            if entry.closed_local is not None:
                return self.round_row(entry)
        return None

    def close(self) -> None:
        self.record.close()
