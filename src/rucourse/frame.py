"""The run's frame and closing panel: pure renderers of a RunView or RunOutcome."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from rich.console import Group, RenderableType
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

from . import theme
from .ledger import CourseTally
from .outcome import Outcome
from .view import RunView
from .window import Phase

if TYPE_CHECKING:
    from .runner import RunOutcome


def format_duration(seconds: float) -> str:
    minutes, secs = divmod(int(max(seconds, 0)), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} 小时 {minutes:02d} 分"
    if minutes:
        return f"{minutes} 分 {secs:02d} 秒"
    return f"{secs} 秒"


def render(view: RunView, *, tick: int = 0) -> RenderableType:
    """The whole frame: what it is doing, the session, and the courses."""
    body: list[RenderableType] = [
        _status(view, tick),
        _second_line(view),
        Rule("课程", style=theme.STYLE_FRAME, align="left"),
        _courses(view.courses),
    ]
    if view.wins:
        won = Text(f"{theme.OK} 选上了 {'、'.join(view.wins)}", theme.STYLE_OK)
        body.insert(0, won)
    return theme.frame(Group(*body), "rucourse")


def _at(moment: datetime, now: datetime, pattern: str) -> str:
    """A time of day, with the date in front when it is not today."""
    day = "" if moment.date() == now.date() else f"{moment:%m-%d} "
    return day + format(moment, pattern)


def _status(view: RunView, tick: int) -> Text:
    """What the run is doing, and when the next thing happens."""

    def until(moment: datetime) -> str:
        left = format_duration((moment - view.now).total_seconds())
        return f"{_at(moment, view.now, '%H:%M:%S')}（还有 {left}）"

    if view.phase is Phase.FINISHED:
        return Text(f"{theme.STOPPED} 已结束", theme.STYLE_DIM)
    if view.phase is Phase.SENDING and not view.closed:
        return Text(
            f"{theme.SENDING} 正在发送，第 {view.rounds} 轮", theme.STYLE_SENDING
        )
    if view.closed:
        text = "今晚已关闭，每次放名额时探测一次"
        if view.release_at is not None:
            text += f"，下次 {until(view.release_at)}"
    elif view.holding_for is not None:
        text = f"等待到 {until(view.holding_for)}"
    elif view.release_at is not None:
        text = f"下次放名额 {until(view.release_at)}"
    else:
        text = "等待中"
    spinner = theme.SPINNER_FRAMES[tick % len(theme.SPINNER_FRAMES)]
    return Text(f"{spinner} {text}", theme.STYLE_WAITING)


def _second_line(view: RunView) -> Text:
    if view.session_renewing:
        text = Text("正在登录…", theme.STYLE_WARNING)
    elif view.session_retrying:
        text = Text("登录失效，下轮后重试", theme.STYLE_BLOCKED)
    elif view.session_lost:
        text = Text("登录失效", theme.STYLE_BLOCKED)
    elif view.session_checked_at is not None:
        text = Text(f"{view.session_checked_at:%H:%M} 登录有效", theme.STYLE_OK)
    else:
        text = Text("还没检查登录", theme.STYLE_DIM)
    text.append(
        f" · {format_duration(view.elapsed)} 内 {view.total_requests} 个请求",
        "default",
    )
    if view.stop_time is not None:
        text.append(f" · {_at(view.stop_time, view.now, '%H:%M')} 停止", "default")
    return text


def _courses(courses: tuple[CourseTally, ...]) -> Table:
    table = theme.table("#", "课程", "已发", "最近回复", numbers=("#", "已发"))
    for row in courses:
        won = row.outcomes[Outcome.SELECTED] > 0
        table.add_row(
            str(row.position + 1),
            Text(row.name, theme.STYLE_COURSE),
            str(row.outcomes.total()),
            Text(row.last_reply, theme.STYLE_OK if won else ""),
        )
    return table


def closing_panel(outcome: RunOutcome) -> RenderableType:
    """The run's last word: why it stopped, what it won, what each Course was told."""
    lines: list[RenderableType] = [
        Text(
            f"{theme.STOPPED} 已停止：{outcome.reason} · "
            f"{format_duration(outcome.elapsed)} 内 {outcome.requests} 个请求",
            theme.STYLE_TITLE,
        )
    ]
    if outcome.selected:
        lines.append(
            Text(f"{theme.OK} 选上了 {'、'.join(outcome.selected)}", theme.STYLE_OK)
        )
    if outcome.pending:
        lines.append(
            Text(
                f"{theme.PENDING} 还没选上 {'、'.join(outcome.pending)}",
                theme.STYLE_WARNING,
            )
        )
    if outcome.dropped:
        why = "、".join(f"{name}（{reason}）" for name, reason in outcome.dropped)
        lines.append(Text(f"{theme.PENDING} 停止尝试 {why}", theme.STYLE_WARNING))
    if outcome.per_course:
        table = theme.table("课程", "请求数", "回复", numbers=("请求数",))
        table.columns[2].overflow = "fold"
        for name, requests, breakdown in outcome.per_course:
            table.add_row(Text(name, theme.STYLE_COURSE), str(requests), breakdown)
        lines.append(table)
    return theme.frame(Group(*lines), "rucourse")
