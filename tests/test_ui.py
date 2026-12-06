from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from io import StringIO
from typing import Any

import pytest
from rich.console import Console, RenderableType

from rucourse.frame import closing_panel, render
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
    closed=False,
    holding_for=None,
    session_checked_at=NOW,
    session_renewing=False,
    session_lost=False,
    session_retrying=False,
    elapsed=3725.0,
    stop_time=datetime(2026, 9, 12, 6, 0),
    total_requests=539,
    rounds=7,
    courses=(
        CourseTally(position=0, name="算法", last_reply="无余量", resolved=False),
    ),
    wins=(),
)


def _plain(renderable: RenderableType) -> str:
    buffer = StringIO()
    Console(file=buffer, width=100).print(renderable)
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("changes", "text"),
    [
        ({}, "下次放名额 01:04:22（还有 2 分 19 秒）"),
        ({"phase": Phase.SENDING}, "正在发送，第 7 轮"),
        ({"phase": Phase.FINISHED}, "已结束"),
        ({"holding_for": NOW + timedelta(hours=1)}, "等待到 02:02:03"),
        ({"holding_for": NOW + timedelta(days=1)}, "等待到 09-13 01:02:03"),
        ({}, "06:00 停止"),
        ({"stop_time": datetime(2026, 9, 13, 8, 0)}, "09-13 08:00 停止"),
        (
            {"phase": Phase.SENDING, "closed": True},
            "今晚已关闭，每次放名额时探测一次",
        ),
        ({"session_renewing": True}, "正在登录…"),
        ({"session_lost": True}, "登录失效"),
        # Not the last good check's "登录有效": that check is out of date.
        (
            {"session_retrying": True, "session_checked_at": NOW},
            "登录失效，下轮后重试",
        ),
        ({"wins": ("线性代数",)}, "选上了 线性代数"),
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
        per_course=[("算法", 60, "无余量 59，选上 1")],
        requests=60,
        elapsed=300,
        reason="到了停止时间",
    )
    panel = _plain(closing_panel(outcome))
    assert "已停止：到了停止时间 · 5 分 00 秒 内 60 个请求" in panel
    assert "选上了 算法" in panel
    assert "还没选上 编译" in panel
    assert "无余量 59，选上 1" in panel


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
