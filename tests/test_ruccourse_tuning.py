"""tune: what the Round records say, and what to change because of it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ruccourse.settings import CourseSettings
from ruccourse.tuning import advise, gather


def _write(runs: Path, name: str, lines: list[dict[str, Any]]) -> None:
    runs.mkdir(parents=True, exist_ok=True)
    (runs / name).write_text(
        "".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8"
    )


def _round(
    index: int, *, p50: float = 0.07, offset: float = 0.3, **outcomes: int
) -> dict[str, Any]:
    return {
        "kind": "round",
        "index": index,
        "sent": sum(outcomes.values()),
        "outcomes": {k.replace("_", " "): v for k, v in outcomes.items()},
        "latency": {"p50": p50, "p90": p50 * 1.3, "max": p50 * 2},
        "offset": offset,
    }


def test_too_few_rounds_says_so_and_nothing_else(tmp_path: Path) -> None:
    _write(tmp_path / "runs", "2026-09-11T23-00-00.jsonl", [_round(1, no_seats=50)])
    advice = advise(gather(tmp_path / "runs"), CourseSettings())
    assert len(advice) == 1
    assert "three or more" in advice[0].finding
    assert advice[0].command is None


def test_a_course_already_taken_is_not_called_no_seats_or_a_refusal(
    tmp_path: Path,
) -> None:
    """On a real record one Round consisted of a single "already taken" reply
    -- the course was Resolved before the Round began -- and `tune` called
    it "every reply was no seats or a refusal", which is untrue of it."""
    runs = tmp_path / "runs"
    _write(runs, "a.jsonl", [_round(1, no_seats=50), _round(2, no_seats=50)])
    _write(runs, "b.jsonl", [_round(1, already_taken=1)])

    advice = advise(gather(runs), CourseSettings())

    finding = advice[0].finding
    assert "No seat sighted in 3 Rounds" in finding
    assert '1 "already taken" reply ended' in finding
    assert "the rest were" in finding
    assert advice[0].command is None


def test_a_seat_seen_after_the_peak_asks_for_a_longer_one(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    _write(
        runs,
        "2026-09-11T23-00-00.jsonl",
        [
            _round(1, no_seats=100),
            {"kind": "reply", "outcome": "selected", "seconds_in": 6.4},
            _round(2, no_seats=99, selected=1),
            {"kind": "reply", "outcome": "already taken", "seconds_in": -15.0},
            _round(3, no_seats=98, already_taken=2),
        ],
    )
    evidence = gather(runs)
    assert evidence.runs == 1
    assert evidence.rounds == 3
    assert evidence.sightings == [6.4]  # "already taken" is our own timetable
    advice = advise(evidence, CourseSettings())
    commands = [a.command for a in advice if a.command]
    assert commands == ["config peak_seconds 10"]  # covers +6.4s with a margin
    assert any("1 seat(s) sighted, at +6.4s" in a.finding for a in advice)
    assert any("steady" in a.finding for a in advice)


def test_refusals_ask_for_a_lower_rate(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    _write(
        runs,
        "2026-09-11T23-00-00.jsonl",
        [_round(i, no_seats=50, refused=50) for i in (1, 2, 3)],
    )
    advice = advise(gather(runs), CourseSettings(requests_per_second=4))
    assert "config requests_per_second 2" in [a.command for a in advice]
    assert any("No seat sighted" in a.finding for a in advice)


def test_two_reasons_for_a_longer_peak_give_one_command(tmp_path: Path) -> None:
    """Late seats and slow replies both ask for `peak_seconds`; the reader
    must not be handed two commands for one key and left to choose."""
    runs = tmp_path / "runs"
    _write(
        runs,
        "2026-09-11T23-00-00.jsonl",
        [
            _round(1, p50=1.4, no_seats=100),
            {"kind": "reply", "outcome": "selected", "seconds_in": 6.4},
            _round(2, p50=1.4, no_seats=99, selected=1),
            _round(3, p50=1.4, no_seats=98),
        ],
    )
    advice = advise(gather(runs), CourseSettings())
    commands = [a.command for a in advice if a.command]
    assert commands == ["config peak_seconds 10"]
    assert any("over a second" in a.finding for a in advice)


def test_refusals_at_the_floor_rate_are_a_finding_without_a_command(
    tmp_path: Path,
) -> None:
    runs = tmp_path / "runs"
    _write(
        runs,
        "2026-09-11T23-00-00.jsonl",
        [_round(i, no_seats=50, refused=50) for i in (1, 2, 3)],
    )
    advice = advise(gather(runs), CourseSettings(requests_per_second=0.5))
    refusals = next(a for a in advice if "refusals" in a.finding)
    assert refusals.command is None


def test_rehearsals_stand_in_only_while_no_real_round_is_on_record(
    tmp_path: Path,
) -> None:
    """A rehearsal's record is what lets `tune` be tried before a real night;
    it is said to be a rehearsal, and never summed with real Rounds."""
    runs = tmp_path / "runs"
    rehearsals = runs / "rehearsals"
    _write(rehearsals, "r.jsonl", [_round(i, no_seats=50) for i in (1, 2, 3)])

    evidence = gather(runs, rehearsals)
    assert evidence.rehearsed is True
    assert evidence.rounds == 3

    # Real Rounds, however few, are neither hidden behind rehearsed ones nor
    # padded out with them.
    _write(runs, "a.jsonl", [_round(1, no_seats=50)])
    evidence = gather(runs, rehearsals)
    assert evidence.rehearsed is False
    assert evidence.rounds == 1
