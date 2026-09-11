from __future__ import annotations

import json
import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from statistics import quantiles
from typing import IO, Any, cast

from .clock import Clock, ServerClock, SystemClock
from .course import Course
from .outcome import Outcome, SelectionResult

LOGGER = logging.getLogger("ruccourse")


def _no_latencies() -> list[float]:
    return []


def _no_outcomes() -> Counter[str]:
    return Counter()


@dataclass(slots=True)
class RoundEntry:
    """One Round, as the record will remember it."""

    index: int
    mark: datetime | None
    """The Seat release this Round was aimed at, on the Server clock. None for
    a Burst, which is aimed at nothing."""
    opened_local: datetime
    opened_server: datetime
    closed_local: datetime | None = None
    sent: int = 0
    peak_sent: int = 0
    """Of those, launched inside the Peak."""
    peak_inflight: int = 0
    offset: float = 0.0
    outcomes: Counter[str] = field(default_factory=_no_outcomes)
    latencies: list[float] = field(default_factory=_no_latencies)
    first_notable: float | None = None
    """Seconds past the mark when the first reply other than "no seats"
    landed. The one number that says whether the Peak was aimed right --
    so an undelivered request, which never reached the system, is not one."""
    won: int = 0
    """Seats won in this Round."""

    @property
    def replies(self) -> int:
        return len(self.latencies)

    def as_json(self) -> dict[str, Any]:
        return {
            "kind": "round",
            "index": self.index,
            "mark": _iso(self.mark),
            "opened_local": _iso(self.opened_local),
            "opened_server": _iso(self.opened_server),
            "closed_local": _iso(self.closed_local),
            "sent": self.sent,
            "peak_sent": self.peak_sent,
            "replies": self.replies,
            "outcomes": dict(self.outcomes),
            "latency": _latency_summary(self.latencies),
            "offset": round(self.offset, 3),
            "peak_inflight": self.peak_inflight,
        }


@dataclass(slots=True, frozen=True)
class Win:
    course_name: str
    entry: RoundEntry
    seconds_in: float
    """Seconds past the mark on the Server clock; past the opening for a Burst."""


class RunRecord:
    """The Round record: what every Round did, written as it happens.

    Two lines of JSON per event, never the whole story in memory: a night is
    long and a crash at four in the morning must not take the evidence of the
    first three hours with it. Round lines carry the counts and the latency
    spread; a reply gets a line of its own only when it said something other
    than "no seats", because that is the answer to sixty of every sixty-one
    requests and the interesting sixty-first is what tuning needs to find.

    Nothing from a Payload, a cookie or a token is ever written here.
    """

    def __init__(
        self,
        *,
        path: Path | None = None,
        clock: Clock | None = None,
        server_clock: ServerClock | None = None,
    ) -> None:
        self.path = path
        self.clock: Clock = clock or SystemClock()
        self.server_clock = server_clock or ServerClock(self.clock)
        self.entries: list[RoundEntry] = []
        self.wins: list[Win] = []
        self._current: RoundEntry | None = None
        self._file: IO[str] | None = None
        self._won: set[int] = set()

    @property
    def current(self) -> RoundEntry | None:
        return self._current

    def start_round(self, *, mark: datetime | None) -> RoundEntry:
        entry = RoundEntry(
            index=len(self.entries) + 1,
            mark=mark,
            opened_local=self.clock.now(),
            opened_server=self.server_clock.now(),
        )
        self.entries.append(entry)
        self._current = entry
        return entry

    def record(self, course: Course, result: SelectionResult) -> None:
        """Count one reply against the Round in progress."""
        entry = self._current
        if entry is None or result.sent_at is None or result.latency is None:
            return
        entry.outcomes[result.outcome.value] += 1
        entry.latencies.append(result.latency)
        received_server = (
            result.sent_at
            + timedelta(seconds=result.latency)
            + timedelta(seconds=self.server_clock.offset)
        )
        origin = entry.mark if entry.mark is not None else entry.opened_server
        seconds_in = (received_server - origin).total_seconds()
        if result.selected and course.position not in self._won:
            self._won.add(course.position)
            self.wins.append(Win(course.name, entry, seconds_in))
            entry.won += 1
        if result.outcome is Outcome.NO_SEATS:
            return
        if entry.first_notable is None and result.outcome is not Outcome.UNDELIVERED:
            entry.first_notable = seconds_in
        self._write(
            {
                "kind": "reply",
                "round": entry.index,
                "course": course.name,
                "outcome": result.outcome.value,
                "error_code": result.error_code,
                "status": result.status,
                "sent_local": _iso(result.sent_at),
                "received_server": _iso(received_server),
                "seconds_in": round(seconds_in, 3),
                "latency": round(result.latency, 3),
            }
        )

    def end_round(self, *, sent: int, peak_inflight: int, peak_sent: int = 0) -> None:
        entry = self._current
        if entry is None:
            return
        self._current = None
        entry.sent = sent
        entry.peak_sent = peak_sent
        entry.peak_inflight = peak_inflight
        entry.closed_local = self.clock.now()
        entry.offset = self.server_clock.offset
        if sent == 0:
            # A Round that never opened is not evidence of anything.
            self.entries.remove(entry)
            return
        self._write(entry.as_json())

    def closure(self, *, entered: bool, resume_at: datetime | None = None) -> None:
        """Note going into, or coming out of, a Closure."""
        self._write(
            {
                "kind": "closure",
                "entered" if entered else "left": _iso(self.clock.now()),
                "resume_at": _iso(resume_at),
            }
        )

    def describe_wins(self) -> list[str]:
        """One line per seat won, in the terms a morning reader wants."""
        total = len(self.entries)
        lines: list[str] = []
        for win in self.wins:
            entry = win.entry
            if entry.mark is None:
                when = f"{win.seconds_in:.1f}s into the burst"
            else:
                when = f"at {win.seconds_in:+.1f}s from the {entry.mark:%H:%M} mark"
            lines.append(
                f"Won {win.course_name} {when} (Round {entry.index} of {total}, "
                f"{entry.sent} requests, offset {entry.offset:+.1f}s)"
            )
        return lines

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

    def _write(self, line: dict[str, Any]) -> None:
        if self.path is None:
            return
        try:
            if self._file is None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._file = self.path.open("a", encoding="utf-8")
            self._file.write(json.dumps(line, ensure_ascii=False) + "\n")
            self._file.flush()
        except OSError as exc:
            # The record is evidence, not the run. Losing it is worth one
            # line; stopping a night over it is not.
            LOGGER.warning("Could not write the round record (%s); continuing.", exc)
            self.path = None


@dataclass(frozen=True, slots=True)
class LastRun:
    """A finished run, read back from its Round record: the morning glance."""

    started: datetime
    rounds: int
    sent: int
    outcomes: Counter[str]
    won: list[str]

    def describe(self) -> str:
        replies = ", ".join(f"{n} {o}" for o, n in self.outcomes.most_common())
        won = ", ".join(self.won) if self.won else "nothing won"
        return (
            f"Last run {self.started:%Y-%m-%d %H:%M}: {self.rounds} round"
            f"{'s' if self.rounds != 1 else ''}, {self.sent} sent"
            f"{f' — {replies}' if replies else ''} · {won}"
        )


def last_run(runs_dir: Path) -> LastRun | None:
    """The newest Round record with at least one Round in it."""
    for path in sorted(runs_dir.glob("*.jsonl"), reverse=True):
        summary = _read_record(path)
        if summary is not None:
            return summary
    return None


def _read_record(path: Path) -> LastRun | None:
    rounds = sent = 0
    outcomes: Counter[str] = Counter()
    won: list[str] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        started = datetime.strptime(path.stem, "%Y-%m-%dT%H-%M-%S")
    except (OSError, ValueError):
        return None
    for line in lines:
        try:
            entry = cast(dict[str, Any], json.loads(line))
        except ValueError:
            continue
        if entry.get("kind") == "round":
            rounds += 1
            sent += int(entry.get("sent", 0))
            outcomes.update(cast(dict[str, int], entry.get("outcomes", {})))
        elif entry.get("kind") == "reply" and entry.get("outcome") == "selected":
            course = str(entry.get("course", ""))
            if course and course not in won:
                won.append(course)
    if rounds == 0:
        return None
    return LastRun(started, rounds, sent, outcomes, won)


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat(timespec="milliseconds")


def _latency_summary(latencies: list[float]) -> dict[str, float] | None:
    if not latencies:
        return None
    if len(latencies) == 1:
        p50 = p90 = latencies[0]
    else:
        cuts = quantiles(latencies, n=10, method="inclusive")
        p50, p90 = cuts[4], cuts[8]
    return {
        "p50": round(p50, 3),
        "p90": round(p90, 3),
        "max": round(max(latencies), 3),
    }
