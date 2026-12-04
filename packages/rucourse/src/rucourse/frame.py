"""The run's frame and closing panel: pure renderers of a `RunView` or a
`RunOutcome`."""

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
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def render(view: RunView, *, tick: int = 0) -> RenderableType:
    """The whole frame: what it is doing, the session, and the courses."""
    body: list[RenderableType] = [
        _status(view, tick),
        _second_line(view),
        Rule("Courses", style=theme.STYLE_FRAME, align="left"),
        _courses(view.courses),
    ]
    if view.wins:
        body.insert(0, Text(f"{theme.OK} Won {', '.join(view.wins)}", theme.STYLE_OK))
    return theme.frame(Group(*body), "rucourse")


def _status(view: RunView, tick: int) -> Text:
    """The line to read at two in the morning: what is it doing, and when does
    the next thing happen."""

    def until(moment: datetime) -> str:
        left = format_duration((moment - view.now).total_seconds())
        return f"{moment:%H:%M:%S} (in {left})"

    if view.phase is Phase.FINISHED:
        return Text(f"{theme.STOPPED} Finished", theme.STYLE_DIM)
    if view.phase is Phase.SENDING and view.resume_at is None:
        return Text(
            f"{theme.SENDING} Sending, round {view.rounds}", theme.STYLE_SENDING
        )
    if view.resume_at is not None:
        text = f"Closed for the night, reopens {until(view.resume_at)}"
        if view.next_probe is not None:
            text += f", next probe {view.next_probe:%H:%M}"
    elif view.holding_for is not None:
        text = f"Holding for {until(view.holding_for)}"
    elif view.release_at is not None:
        text = f"Next release {until(view.release_at)}"
    else:
        text = "Waiting"
    if view.activity:
        text += f" · {view.activity}…"
    spinner = theme.SPINNER_FRAMES[tick % len(theme.SPINNER_FRAMES)]
    return Text(f"{spinner} {text}", theme.STYLE_WAITING)


def _second_line(view: RunView) -> Text:
    if view.session_renewing:
        text = Text("Signing in…", theme.STYLE_WARNING)
    elif view.session_lost:
        text = Text("Session lost", theme.STYLE_BLOCKED)
    elif view.session_checked_at is not None:
        text = Text(f"Session ok at {view.session_checked_at:%H:%M}", theme.STYLE_OK)
    else:
        text = Text("Session not checked yet", theme.STYLE_DIM)
    text.append(
        f" · {view.total_requests} requests in {format_duration(view.elapsed)}",
        "default",
    )
    if view.stop_time is not None:
        text.append(f" · stops {view.stop_time:%H:%M}", "default")
    return text


def _courses(courses: tuple[CourseTally, ...]) -> Table:
    table = theme.table("#", "Course", "Sent", "Last reply", numbers=("#", "Sent"))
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
            f"{theme.STOPPED} Stopped: {outcome.reason} · {outcome.requests} requests "
            f"in {format_duration(outcome.elapsed)}",
            theme.STYLE_TITLE,
        )
    ]
    if outcome.selected:
        lines.append(
            Text(f"{theme.OK} Won {', '.join(outcome.selected)}", theme.STYLE_OK)
        )
    if outcome.pending:
        lines.append(
            Text(
                f"{theme.PENDING} Still wanted {', '.join(outcome.pending)}",
                theme.STYLE_WARNING,
            )
        )
    if outcome.per_course:
        table = theme.table(
            "Course", "Requests", "What came back", numbers=("Requests",)
        )
        table.columns[2].overflow = "fold"
        for name, requests, breakdown in outcome.per_course:
            table.add_row(Text(name, theme.STYLE_COURSE), str(requests), breakdown)
        lines.append(table)
    return theme.frame(Group(*lines), "rucourse")
