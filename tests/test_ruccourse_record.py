"""The Round record: the only evidence a Round leaves behind."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from ruccourse.clock import ServerClock
from ruccourse.course import Course
from ruccourse.outcome import classify_result
from ruccourse.paths import CoursePaths
from ruccourse.record import RunRecord
from ruccourse.settings import CourseSettings
from ruccourse.simulation import (
    FakeClock,
    plausible_system,
    run_simulation,
    simulated_courses,
)
from ruccourse.window import RoundWindow

AT_THE_MARK = datetime(2026, 9, 11, 13, 0, 0)
SECRET = "payload-field-that-must-never-be-written"


def _course(name: str = "wanted", position: int = 0) -> Course:
    return Course.from_payload({"ktmc_name": name, "jczy013id": SECRET}, position)


def _reply(course: Course, code: str, *, at: datetime, latency: float) -> Any:
    return replace(
        classify_result(course.name, {"errorCode": code}),
        sent_at=at,
        latency=latency,
    )


def _lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def test_a_round_is_written_with_its_replies_placed_against_the_mark(
    tmp_path: Path,
) -> None:
    clock = FakeClock(AT_THE_MARK - timedelta(seconds=15))
    record = RunRecord(path=tmp_path / "run.jsonl", clock=clock)
    course = _course()

    record.start_round(mark=AT_THE_MARK)
    sent = clock.now()
    no_seats = "eywxt.save.stuLimit.error"
    busy = "服务器繁忙，请稍后再试！"
    record.record(course, _reply(course, no_seats, at=sent, latency=0.4))
    record.record(course, _reply(course, busy, at=sent, latency=0.6))
    clock.advance(17.0)
    record.record(course, _reply(course, "success", at=clock.now(), latency=1.2))
    record.end_round(sent=3, peak_inflight=2)
    record.close()

    lines = _lines(record.path)  # type: ignore[arg-type]
    kinds = [line["kind"] for line in lines]
    # "no seats" is the answer to nearly every request and gets no line of
    # its own; a refusal and a win do.
    assert kinds == ["reply", "reply", "round"]
    refused, won, round_ = lines
    assert refused["outcome"] == "refused"
    assert refused["seconds_in"] == pytest.approx(-14.4)
    assert won["outcome"] == "selected"
    # Sent 2s past the mark, answered 1.2s later.
    assert won["seconds_in"] == pytest.approx(3.2)
    assert round_["sent"] == 3
    assert round_["replies"] == 3
    assert round_["outcomes"] == {"no seats": 1, "refused": 1, "selected": 1}
    assert round_["latency"] == {"p50": 0.6, "p90": 1.08, "max": 1.2}
    assert round_["peak_inflight"] == 2
    assert round_["mark"] == "2026-09-11T13:00:00.000"


def test_the_summary_says_where_the_seat_was_won() -> None:
    clock = FakeClock(AT_THE_MARK - timedelta(seconds=15))
    record = RunRecord(clock=clock)
    course = _course()

    record.start_round(mark=AT_THE_MARK)
    record.end_round(sent=40, peak_inflight=8)
    record.start_round(mark=AT_THE_MARK + timedelta(minutes=5))
    clock.advance(317.0)
    record.record(course, _reply(course, "success", at=clock.now(), latency=1.2))
    # A second success for the same course is the same seat, not a second win.
    record.record(course, _reply(course, "success", at=clock.now(), latency=1.3))
    record.end_round(sent=71, peak_inflight=8)

    assert record.describe_wins() == [
        "Won wanted at +3.2s from the 13:05 mark (Round 2 of 2, 71 requests, "
        "offset +0.0s)"
    ]


def test_a_burst_is_measured_from_its_opening() -> None:
    clock = FakeClock(AT_THE_MARK)
    record = RunRecord(clock=clock)
    course = _course()

    record.start_round(mark=None)
    clock.advance(3.0)
    record.record(course, _reply(course, "success", at=clock.now(), latency=0.1))
    record.end_round(sent=6, peak_inflight=6)

    assert record.describe_wins() == [
        "Won wanted 3.1s into the burst (Round 1 of 1, 6 requests, offset +0.0s)"
    ]


def test_a_round_that_sent_nothing_leaves_no_trace(tmp_path: Path) -> None:
    record = RunRecord(path=tmp_path / "run.jsonl", clock=FakeClock())

    record.start_round(mark=AT_THE_MARK)
    record.end_round(sent=0, peak_inflight=0)
    record.start_round(mark=AT_THE_MARK)
    record.end_round(sent=1, peak_inflight=1)
    record.close()

    lines = _lines(record.path)  # type: ignore[arg-type]
    assert [line["index"] for line in lines] == [1]


def test_nothing_from_the_payload_reaches_the_record(tmp_path: Path) -> None:
    clock = FakeClock(AT_THE_MARK)
    record = RunRecord(path=tmp_path / "run.jsonl", clock=clock)
    course = _course()

    record.start_round(mark=AT_THE_MARK)
    record.record(course, _reply(course, "success", at=clock.now(), latency=0.1))
    record.end_round(sent=1, peak_inflight=1)
    record.close()

    assert SECRET not in (tmp_path / "run.jsonl").read_text("utf-8")


def test_an_unwritable_record_does_not_stop_the_run(tmp_path: Path) -> None:
    blocked = tmp_path / "not-a-dir"
    blocked.write_text("")
    record = RunRecord(path=blocked / "run.jsonl", clock=FakeClock())

    record.start_round(mark=AT_THE_MARK)
    record.end_round(sent=1, peak_inflight=1)

    assert record.path is None


def test_the_mark_is_the_release_the_window_is_aimed_at() -> None:
    settings = CourseSettings(round_interval_minutes=5)

    # Waiting, at 13:02:30: the next mark is 13:05.
    clock = FakeClock(AT_THE_MARK + timedelta(minutes=2, seconds=30))
    window = RoundWindow(settings, ServerClock(clock), clock)
    assert window.mark() == AT_THE_MARK + timedelta(minutes=5)

    # Open, at 12:59:50 and at 13:00:10: the mark is 13:00 both times.
    for seconds in (-10, 10):
        clock = FakeClock(AT_THE_MARK + timedelta(seconds=seconds))
        window = RoundWindow(settings, ServerClock(clock), clock)
        assert window.mark() == AT_THE_MARK


async def test_a_rehearsal_writes_the_same_record_a_night_would(
    tmp_path: Path,
) -> None:
    settings = CourseSettings(silent=True)
    clock = FakeClock(datetime(2026, 9, 11, 22, 0, 0))
    courses = simulated_courses(["wanted", "other"])
    paths = CoursePaths.create(tmp_path)

    report = await run_simulation(
        paths=paths,
        settings=settings,
        courses=courses,
        clock=clock,
        system=plausible_system(clock, courses, settings=settings),
        for_seconds=2 * settings.round_interval_minutes * 60,
    )

    assert report.record_file is not None
    assert report.record_file.parent == paths.runs_dir
    lines = _lines(report.record_file)
    rounds = [line for line in lines if line["kind"] == "round"]
    wins = [line for line in lines if line.get("outcome") == "selected"]
    assert rounds, "a rehearsal of two rounds left no round behind"
    assert all(line["sent"] > 0 for line in rounds)
    assert len(wins) == 1
    # The seat was won inside the window it was released in.
    assert (
        -settings.round_lead_seconds
        <= wins[0]["seconds_in"]
        <= (settings.round_window_seconds - settings.round_lead_seconds)
    )
    assert len(report.wins) == 1
    assert report.wins[0].startswith("Won wanted at ")


def test_the_last_run_is_read_back_from_its_record(tmp_path: Path) -> None:
    from ruccourse.record import last_run

    runs = tmp_path / "runs"
    runs.mkdir()
    lines = [
        {"kind": "round", "index": 1, "sent": 100, "outcomes": {"no seats": 98}},
        {"kind": "reply", "round": 2, "course": "算法", "outcome": "selected"},
        {
            "kind": "round",
            "index": 2,
            "sent": 90,
            "outcomes": {"no seats": 80, "selected": 1},
        },
    ]
    (runs / "2026-09-11T23-40-00.jsonl").write_text(
        "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines),
        encoding="utf-8",
    )
    # Opened, but no Round in it: not evidence of anything.
    (runs / "2026-09-12T01-00-00.jsonl").write_text("", encoding="utf-8")

    last = last_run(runs)
    assert last is not None
    assert last.rounds == 2
    assert last.sent == 190
    assert last.won == ["算法"]
    assert last.describe().startswith("Last run 2026-09-11 23:40: 2 rounds, 190 sent")
    assert last.describe().endswith("178 no seats, 1 selected · 算法")
    assert last_run(tmp_path / "nowhere") is None
