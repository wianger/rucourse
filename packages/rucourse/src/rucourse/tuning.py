"""What the Round records say about aim, and what to change because of it.

Every night writes `runs/*.jsonl`; this is the one thing that reads them
back for a purpose. Two kinds of line carry evidence. A reply of "selected"
is a seat that existed at that second past the mark -- the only direct
sighting of a Seat release there is ("already taken" is not one: it says
the course is on our own timetable already). A Round line carries the
latency spread and the Server clock offset, which say how far a request
lands from where it was aimed.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Any, cast

from .settings import PEAK_LEAD_SECONDS, CourseSettings

SIGHTINGS = ("selected",)
"""The outcome that proves a seat was there."""


@dataclass(slots=True)
class Evidence:
    runs: int = 0
    rounds: int = 0
    sightings: list[float] = field(default_factory=list[float])
    """Seconds past the mark at which a seat was seen to exist."""
    latencies_p50: list[float] = field(default_factory=list[float])
    offsets: list[float] = field(default_factory=list[float])
    outcomes: Counter[str] = field(default_factory=Counter[str])
    rehearsed: bool = False
    """Read from Simulated runs, because there is no real Round on record:
    it shows what this report looks like, not what the academic system does."""

    @property
    def enough(self) -> bool:
        return self.rounds >= 3


def gather(runs_dir: Path, rehearsals_dir: Path | None = None) -> Evidence:
    """The real Rounds; or, while there are none at all, the rehearsed ones,
    said to be so -- never both, since one is evidence about the academic
    system and the other is not, and never rehearsed over real, however few
    the real ones are."""
    evidence = _gather(runs_dir)
    if evidence.rounds or rehearsals_dir is None:
        return evidence
    rehearsed = _gather(rehearsals_dir)
    if rehearsed.rounds == 0:
        return evidence
    rehearsed.rehearsed = True
    return rehearsed


def _gather(runs_dir: Path) -> Evidence:
    evidence = Evidence()
    for path in sorted(runs_dir.glob("*.jsonl")):
        seen_a_round = False
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                entry = cast(dict[str, Any], json.loads(line))
            except ValueError:
                continue
            kind = entry.get("kind")
            if kind == "round":
                seen_a_round = True
                evidence.rounds += 1
                evidence.outcomes.update(
                    cast(dict[str, int], entry.get("outcomes", {}))
                )
                latency = cast(dict[str, float] | None, entry.get("latency"))
                if latency and "p50" in latency:
                    evidence.latencies_p50.append(float(latency["p50"]))
                evidence.offsets.append(float(entry.get("offset", 0.0)))
            elif (
                kind == "reply"
                and entry.get("outcome") in SIGHTINGS
                and entry.get("seconds_in") is not None
            ):
                evidence.sightings.append(float(entry["seconds_in"]))
        if seen_a_round:
            evidence.runs += 1
    return evidence


@dataclass(frozen=True, slots=True)
class Advice:
    finding: str
    command: str | None = None
    """The `config` line that acts on it, when one does."""


def _nothing_sighted(evidence: Evidence) -> str:
    """No seat was seen; say what the replies were instead, because a Round
    that ended on "already taken" or "quota full" was Resolved before it
    began, and calling that "no seats or a refusal" sends the reader looking
    for a release that was never the question."""
    resolved = {
        outcome: count
        for outcome in ("already taken", "quota full")
        if (count := evidence.outcomes.get(outcome, 0))
    }
    if not resolved:
        return (
            f"No seat sighted in {evidence.rounds} Rounds: every reply was "
            '"no seats" or a refusal. Nothing to aim at yet; nothing to change.'
        )
    said = " and ".join(
        f'{count} "{outcome}" {"reply" if count == 1 else "replies"}'
        for outcome, count in resolved.items()
    )
    return (
        f"No seat sighted in {evidence.rounds} Rounds: {said} "
        "ended a course before any release could be seen, and the rest were "
        '"no seats" or a refusal. Nothing to aim at yet; nothing to change.'
    )


def advise(evidence: Evidence, settings: CourseSettings) -> list[Advice]:
    """At most a few sentences. Each names its evidence; each that can be
    acted on gives the command. Never applied for the user."""
    if not evidence.enough:
        return [
            Advice(
                f"{evidence.rounds} Round(s) recorded so far; three or more are "
                "needed before any of this means anything."
            )
        ]
    advice: list[Advice] = []
    peak_from = -PEAK_LEAD_SECONDS
    peak_to = peak_from + settings.peak_seconds
    longer_peak = 0
    """The longest Peak any finding below asks for: two findings that each
    named a different `peak_seconds` left the reader to pick one."""
    if evidence.sightings:
        seen = sorted(evidence.sightings)
        first, last = seen[0], seen[-1]
        inside = sum(peak_from <= s < peak_to for s in seen)
        advice.append(
            Advice(
                f"{len(seen)} seat(s) sighted, at {first:+.1f}s to {last:+.1f}s past "
                f"the mark; {inside} of them inside the Peak "
                f"({peak_from:+d}s to {peak_to:+d}s)."
            )
        )
        if last >= peak_to:
            longer_peak = max(longer_peak, int(last - peak_from) + 2)
            advice.append(
                Advice(
                    f"Seats were still appearing {last:+.1f}s past the mark, after "
                    f"the Peak ended at {peak_to:+d}s."
                )
            )
    else:
        advice.append(Advice(_nothing_sighted(evidence)))
    if evidence.latencies_p50:
        p50 = median(evidence.latencies_p50)
        advice.append(Advice(f"Typical reply took {p50 * 1000:.0f}ms."))
        if p50 > 1.0:
            longer_peak = max(longer_peak, settings.peak_seconds + 2)
            advice.append(
                Advice(
                    "Replies take over a second, so a request aimed at the mark "
                    "lands well after it; open the Peak a little earlier."
                )
            )
    if longer_peak > settings.peak_seconds:
        advice.append(
            Advice(
                f"A Peak of {longer_peak}s would cover what was seen.",
                f"config peak_seconds {longer_peak}",
            )
        )
    if len(evidence.offsets) >= 2:
        spread = max(evidence.offsets) - min(evidence.offsets)
        advice.append(
            Advice(
                f"Server clock offset ran {min(evidence.offsets):+.1f}s to "
                f"{max(evidence.offsets):+.1f}s across Rounds"
                + (
                    "; that is steady."
                    if spread < 1.0
                    else "; that much drift within "
                    "a night means the estimate is being pulled by slow replies."
                )
            )
        )
    refused = evidence.outcomes.get("refused", 0)
    total = sum(evidence.outcomes.values())
    slower = max(0.5, settings.requests_per_second / 2)
    if total and refused / total > 0.2:
        advice.append(
            Advice(
                f"{refused / total:.0%} of replies were refusals: the academic system "
                "is pushing back on the rate.",
                # Never a command that changes nothing: at the floor already,
                # the finding stands on its own.
                f"config requests_per_second {slower:g}"
                if slower < settings.requests_per_second
                else None,
            )
        )
    return advice
