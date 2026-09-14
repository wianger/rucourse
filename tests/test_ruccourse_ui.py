"""Golden frames: one `RunView` per Phase, rendered and read back.

The dashboard draws a view and nothing else, so every state the screen can
be in is a value here -- no runner, no clock, no network.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path

from rich.console import Console
from ruccourse.frame import (
    closing_panel,
    format_countdown,
    format_duration,
    render,
    timeline_line,
    window_title,
)
from ruccourse.runner import RunOutcome
from ruccourse.ui import RunDashboard
from ruccourse.view import CourseRow, RoundRow, RunView
from ruccourse.window import Phase

NOW = datetime(2026, 9, 11, 23, 52, 41)


def _console(buffer: StringIO, width: int = 100) -> Console:
    return Console(file=buffer, force_terminal=True, width=width, no_color=True)


def _render(view: RunView, width: int = 100) -> str:
    """The frame as plain text: what the eye reads, without the styling."""
    console = Console(file=StringIO(), force_terminal=True, width=width, record=True)
    console.print(render(view, width=width))
    return console.export_text()


COURSES = (
    CourseRow(
        position=1,
        name="高等数学",
        sent=420,
        no_seats=398,
        refused=20,
        undelivered=2,
        last_reply="no seats",
        resolved=False,
        selected=False,
    ),
    CourseRow(
        position=2,
        name="线性代数",
        sent=88,
        no_seats=87,
        refused=0,
        undelivered=0,
        last_reply="selected",
        resolved=True,
        selected=True,
    ),
    CourseRow(
        position=3,
        name="大学英语",
        sent=31,
        no_seats=30,
        refused=0,
        undelivered=0,
        last_reply="quota full",
        resolved=True,
        selected=False,
    ),
)

ROUND = RoundRow(
    index=7,
    opened_at=NOW - timedelta(minutes=2, seconds=41),
    mark=NOW - timedelta(minutes=2, seconds=26),
    sent=312,
    peak_sent=200,
    best_latency=0.084,
    first_notable=0.4,
    won=1,
    breakdown="298 no seats, 12 refused, 2 undelivered",
)


def _view(**overrides: object) -> RunView:
    base = RunView(
        now=NOW,
        phase=Phase.INTERLUDE,
        bursting=False,
        release_at=NOW + timedelta(minutes=2, seconds=19),
        resume_at=None,
        activity=None,
        session_checked_at=NOW - timedelta(minutes=2),
        session_renewing=False,
        session_lost=False,
        offset=1.3,
        elapsed=3725.0,
        stop_time=datetime(2026, 9, 12, 6, 0),
        total_requests=539,
        round_index=7,
        round_sent=42,
        inflight=12,
        sent_rate=4.2,
        accepted_rate=3.9,
        target_rate=4.0,
        courses=COURSES,
        rounds=(ROUND,),
        wins=("线性代数",),
    )
    return replace(base, **overrides)  # type: ignore[arg-type]


def test_format_duration() -> None:
    assert format_duration(9) == "9s"
    assert format_duration(75) == "1m15s"
    assert format_duration(3725) == "1h02m05s"


def test_format_countdown() -> None:
    assert format_countdown(12) == "12s"
    assert format_countdown(139) == "2m 19s"
    assert format_countdown(5 * 3600 + 12 * 60) == "5h 12m"


def test_interlude_frame_counts_down_to_the_release() -> None:
    frame = _render(_view(activity="warming connections"))
    assert "INTERLUDE" in frame
    assert "release 23:55:00 in 2m 19s" in frame
    assert "warming connections…" in frame
    assert "server +1.3s" in frame
    assert "stop 06:00" in frame
    assert "Session ok, checked 23:50" in frame


def test_peak_frame_shows_the_round_in_progress() -> None:
    frame = _render(_view(phase=Phase.PEAK, release_at=NOW + timedelta(seconds=2)))
    assert "PEAK" in frame
    assert "in 2s" in frame
    assert "Round 7 · 42 sent · 12 in flight" in frame
    assert "4.2 req/s sent · 3.9 accepted · target 4.0" in frame


def test_shoulder_after_the_mark_says_how_long_ago() -> None:
    frame = _render(_view(phase=Phase.SHOULDER, release_at=NOW - timedelta(seconds=3)))
    assert "SHOULDER" in frame
    assert "3s ago" in frame


def test_burst_is_named_as_such() -> None:
    frame = _render(_view(phase=Phase.SHOULDER, bursting=True, release_at=None))
    assert "BURST" in frame
    assert "SHOULDER" not in frame


def test_closure_frame_says_when_rounds_resume() -> None:
    frame = _render(
        _view(resume_at=NOW + timedelta(hours=6, minutes=8), release_at=None)
    )
    assert "CLOSURE" in frame
    assert "reopens 06:00 in 6h 08m" in frame
    probing = _render(
        _view(
            resume_at=NOW + timedelta(hours=6),
            release_at=None,
            next_probe=NOW + timedelta(minutes=12),
        )
    )
    assert "next probe in 12m 00s" in probing


def test_finished_frame_has_no_countdown() -> None:
    frame = _render(_view(phase=Phase.FINISHED, release_at=None))
    assert "FINISHED" in frame
    assert "release" not in frame


def test_courses_table_tells_a_win_from_a_spent_quota() -> None:
    """Both are Resolved; only one is Selected. They used to be styled alike."""
    frame = _render(_view())
    rows = {
        line.split()[2]: line
        for line in frame.splitlines()
        if len(line.split()) > 2 and line.split()[1].isdigit()
    }
    assert "✔ selected" in rows["线性代数"]
    assert "quota full" in rows["大学英语"]
    assert "✔" not in rows["大学英语"]
    # The table has the outcome breakdown, not one unproductive percentage.
    for header in ("Sent", "No seats", "Refused", "Undelivered", "Last reply"):
        assert header in frame
    assert "%" not in frame


def test_wins_banner_sits_above_the_frame() -> None:
    frame = _render(_view())
    assert frame.index("WON  线性代数") < frame.index("ruccourse")
    assert "WON" not in _render(_view(wins=()))


def test_session_states() -> None:
    assert "Session signing in…" in _render(_view(session_renewing=True))
    assert "Session lost" in _render(_view(session_lost=True))
    assert "Session unchecked" in _render(_view(session_checked_at=None))


def test_rounds_panel_lists_recent_rounds() -> None:
    frame = _render(_view())
    assert "Rounds" in frame
    assert "84ms" in frame
    assert "+0.4s" in frame
    assert "✔ 1" in frame


def test_narrow_terminal_drops_the_rounds_panel() -> None:
    frame = _render(_view(), width=60)
    assert "Rounds" not in frame
    assert "Undeliv." in frame
    assert "高等数学" in frame


def test_timeline_line_is_the_round_record_in_one_breath() -> None:
    line = timeline_line(ROUND).plain
    assert line.startswith("23:50:00  Round 7 · 312 sent (200 in peak) · best 84ms")
    assert (
        '298 no seats, 12 refused, 2 undelivered · first non-"no seats" +0.4s' in line
    )
    assert line.endswith("✔ 1 won")


def test_window_title_says_what_a_glance_needs() -> None:
    assert window_title(_view()) == "ruccourse · 1 won · release in 2m 19s"
    assert window_title(_view(phase=Phase.PEAK)) == "ruccourse · 1 won · Peak now"
    assert (
        window_title(_view(wins=(), resume_at=NOW + timedelta(hours=6)))
        == "ruccourse · closed until 05:52"
    )
    assert window_title(_view(wins=(), phase=Phase.FINISHED)) == "ruccourse · finished"


def test_dashboard_yields_the_terminal_while_paused() -> None:
    """A sign-in prompt has to be readable; the live table must step aside."""
    buffer = StringIO()
    with RunDashboard(_console(buffer), enabled=True) as dashboard:
        dashboard.update(_view())
        with dashboard.paused():
            assert dashboard._live is not None  # pyright: ignore[reportPrivateUsage]
            assert not dashboard._live.is_started  # pyright: ignore[reportPrivateUsage]
            dashboard.console.print("sign in here")
        assert dashboard._live.is_started  # pyright: ignore[reportPrivateUsage]
    assert "sign in here" in buffer.getvalue()


def test_say_leaves_a_line_above_the_frame_only_while_live() -> None:
    buffer = StringIO()
    dashboard = RunDashboard(_console(buffer), enabled=True)
    dashboard.say("too early")
    with dashboard:
        dashboard.say("in scrollback")
    assert "too early" not in buffer.getvalue()
    assert "in scrollback" in buffer.getvalue()


def test_disabled_dashboard_writes_nothing() -> None:
    buffer = StringIO()
    with RunDashboard(_console(buffer), enabled=False) as dashboard:
        dashboard.update(_view())
        dashboard.say("nothing")
    assert buffer.getvalue() == ""


def _outcome(**overrides: object) -> RunOutcome:
    base = RunOutcome(
        selected=["线性代数"],
        pending=["高等数学"],
        per_course=[("高等数学", 420, "398 no seats, 20 refused, 2 undelivered")],
        wins=["Won 线性代数 at +0.4s from the 23:50 mark (Round 7 of 9)"],
        requests=539,
        elapsed=3725.0,
        record_file=Path("/state/runs/2026-09-11.jsonl"),
        reason="stop time reached",
    )
    return replace(base, **overrides)  # type: ignore[arg-type]


def _panel(outcome: RunOutcome) -> str:
    console = Console(file=StringIO(), force_terminal=True, width=100, record=True)
    console.print(closing_panel(outcome))
    return console.export_text()


def test_closing_panel_says_why_and_what_was_won() -> None:
    text = _panel(_outcome())
    assert "Stopped: stop time reached · 539 requests in 1h02m05s" in text
    assert "✔ Won 线性代数" in text
    assert "+0.4s from the 23:50 mark" in text
    assert "Still wanted 高等数学" in text
    assert "398 no seats, 20 refused, 2 undelivered" in text
    assert "Round record: /state/runs/2026-09-11.jsonl" in text
    assert "rehearsal" not in text


def test_closing_panel_for_a_rehearsal_says_so_and_names_its_record() -> None:
    """The record is the one thing a rehearsal leaves behind: it used to be
    hidden because it lived in a scratch directory that was gone by now."""
    text = _panel(_outcome(rehearsal=True))
    assert "ruccourse rehearsal" in text
    assert "A rehearsal only" in text
    assert "Round record: /state/runs/2026-09-11.jsonl" in text


def test_closing_panel_default_reason_is_interrupted() -> None:
    assert "Stopped: interrupted" in _panel(_outcome(reason="interrupted"))


def test_a_hold_says_what_it_is_waiting_for_and_not_a_release() -> None:
    """During `--from` the next mark is not the one being aimed at, so a
    countdown to it would be a countdown to nothing."""
    frame = _render(
        _view(
            release_at=None,
            holding_for=NOW + timedelta(hours=1, minutes=12),
        )
    )
    assert "INTERLUDE" in frame
    assert "holding for 01:04, first round in 1h 12m" in frame
    assert "release" not in frame
