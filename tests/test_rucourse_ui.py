from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from io import StringIO
from typing import Any

import pytest
from rich.console import Console, RenderableType
from rucourse.frame import closing_panel, format_duration, render
from rucourse.ledger import CourseTally
from rucourse.outcome import Outcome
from rucourse.runner import RunOutcome
from rucourse.ui import RunDashboard
from rucourse.view import RunView
from rucourse.window import Phase

NOW = datetime(2026, 9, 12, 1, 2, 3)

VIEW = RunView(
    now=NOW,
    phase=Phase.INTERLUDE,
    release_at=NOW + timedelta(minutes=2, seconds=19),
    resume_at=None,
    next_probe=None,
    holding_for=None,
    activity=None,
    session_checked_at=NOW,
    session_renewing=False,
    session_lost=False,
    elapsed=3725.0,
    stop_time=datetime(2026, 9, 12, 6, 0),
    total_requests=539,
    rounds=7,
    courses=(
        CourseTally(position=0, name="算法", last_reply="no seats", resolved=False),
    ),
    wins=(),
)


def _plain(renderable: RenderableType) -> str:
    buffer = StringIO()
    Console(file=buffer, width=100).print(renderable)
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("seconds", "text"), [(9, "9s"), (139, "2m 19s"), (18720, "5h 12m"), (-1, "0s")]
)
def test_format_duration(seconds: float, text: str) -> None:
    assert format_duration(seconds) == text


@pytest.mark.parametrize(
    ("changes", "text"),
    [
        ({}, "Next release 01:04:22 (in 2m 19s)"),
        ({"phase": Phase.SENDING}, "Sending, round 7"),
        ({"phase": Phase.FINISHED}, "Finished"),
        ({"activity": "checking session"}, "checking session…"),
        ({"holding_for": NOW + timedelta(hours=1)}, "Holding for 02:02:03"),
        (
            {"phase": Phase.SENDING, "resume_at": NOW + timedelta(hours=5)},
            "Closed for the night, reopens 06:02:03",
        ),
        ({"session_renewing": True}, "Signing in…"),
        ({"session_lost": True}, "Session lost"),
        ({"wins": ("线性代数",)}, "Won 线性代数"),
    ],
)
def test_the_frame_says_what_is_happening(changes: dict[str, Any], text: str) -> None:
    frame = _plain(render(replace(VIEW, **changes)))
    assert text in frame
    assert "算法" in frame


def test_the_closing_panel_says_why_and_what_was_won() -> None:
    outcome = RunOutcome(
        selected=["算法"],
        pending=["编译"],
        per_course=[("算法", 60, "59 no seats, 1 selected")],
        requests=60,
        elapsed=300,
        reason="stop time reached",
    )
    panel = _plain(closing_panel(outcome))
    assert "Stopped: stop time reached · 60 requests in 5m 00s" in panel
    assert "Won 算法" in panel
    assert "Still wanted 编译" in panel
    assert "59 no seats, 1 selected" in panel


def test_a_disabled_dashboard_writes_nothing() -> None:
    buffer = StringIO()
    with RunDashboard(Console(file=buffer), enabled=False) as dashboard:
        dashboard.update(VIEW)
        dashboard.say("line")
    assert buffer.getvalue() == ""


def test_a_paused_dashboard_yields_the_terminal() -> None:
    buffer = StringIO()
    console = Console(file=buffer, force_terminal=True, width=80)
    with RunDashboard(console, enabled=True) as dashboard:
        dashboard.update(VIEW)
        with dashboard.paused():
            console.print("sign in here")
    assert "sign in here" in buffer.getvalue()
    assert Outcome.SELECTED.value not in buffer.getvalue()
