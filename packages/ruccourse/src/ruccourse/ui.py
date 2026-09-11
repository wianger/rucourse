from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from types import TracebackType
from typing import TYPE_CHECKING

from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.padding import Padding
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

from . import theme
from .clock import Clock, SystemClock
from .view import RoundRow, RunView
from .window import Phase

if TYPE_CHECKING:
    from .runner import RunOutcome

NARROW_COLUMNS = 70
"""Below this width the Rounds panel goes and the headers shorten."""


def format_duration(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h{minutes:02d}m{secs:02d}s"
    if minutes:
        return f"{minutes}m{secs:02d}s"
    return f"{secs}s"


def format_countdown(seconds: float) -> str:
    """A wait as a person reads it: `2m 19s`, `12s`, `5h 12m`."""
    whole = int(seconds)
    if whole < 60:
        return f"{whole}s"
    minutes, secs = divmod(whole, 60)
    if minutes < 60:
        return f"{minutes}m {secs:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


def _hms(moment: datetime) -> str:
    return moment.strftime("%H:%M:%S")


def phase_label(view: RunView) -> str:
    if view.phase is Phase.FINISHED:
        return "FINISHED"
    if view.closed:
        return "CLOSURE"
    if view.bursting:
        return "BURST"
    return view.phase.name


def _phase_style(view: RunView) -> str:
    label = phase_label(view)
    if label == "PEAK":
        return theme.STYLE_PEAK
    if label in ("SHOULDER", "BURST"):
        return theme.STYLE_SENDING
    if label == "FINISHED":
        return theme.STYLE_DIM
    return theme.STYLE_WAITING


def window_title(view: RunView) -> str:
    """What the terminal tab says, for the glance that never reaches the screen."""
    parts = ["ruccourse"]
    if view.wins:
        parts.append(f"{len(view.wins)} won")
    label = phase_label(view)
    if label == "PEAK":
        parts.append("Peak now")
    elif label == "CLOSURE" and view.resume_at is not None:
        parts.append(f"closed until {view.resume_at:%H:%M}")
    elif label == "FINISHED":
        parts.append("finished")
    elif view.release_at is not None:
        left = (view.release_at - view.now).total_seconds()
        parts.append(f"release in {format_countdown(max(left, 0))}")
    return " · ".join(parts)


def timeline_line(row: RoundRow) -> Text:
    """The line a Round leaves in scrollback: the Round record, in one breath."""
    text = Text()
    text.append(_hms(row.opened_at), style=theme.STYLE_DIM)
    text.append(f"  Round {row.index}", style=theme.STYLE_NAME)
    text.append(f" · {row.sent} sent")
    if row.peak_sent:
        text.append(f" ({row.peak_sent} in peak)")
    if row.best_latency is not None:
        text.append(f" · best {row.best_latency * 1000:.0f}ms")
    text.append(f" · {row.breakdown}")
    if row.first_notable is not None:
        text.append(f' · first non-"no seats" {row.first_notable:+.1f}s')
    if row.won:
        text.append(f" · {theme.OK} {row.won} won", style=theme.STYLE_OK)
    return text


def closing_panel(outcome: RunOutcome) -> RenderableType:
    """The run's last word: why it stopped, what it won, what each Course
    was told, and where the evidence is. Printed after the frame, whatever
    the ending -- Ctrl-C at seven in the morning is the ordinary one."""
    lines: list[RenderableType] = []
    stopped = Text.assemble(
        (f"{theme.STOPPED} Stopped", theme.STYLE_TITLE),
        f": {outcome.reason} · {outcome.requests} requests in "
        f"{format_duration(outcome.elapsed)}",
    )
    lines.append(stopped)
    if outcome.selected:
        lines.append(
            Text.assemble(
                (f"{theme.OK} Won ", theme.STYLE_OK),
                (", ".join(outcome.selected), theme.STYLE_OK),
            )
        )
        lines.extend(
            Padding(Text(line, style=theme.STYLE_DIM), (0, 0, 0, 2))
            for line in outcome.wins
        )
    if outcome.pending:
        lines.append(
            Text.assemble(
                (f"{theme.PENDING} Still wanted ", theme.STYLE_WARNING),
                ", ".join(outcome.pending),
            )
        )
    if outcome.per_course:
        lines.append(Rule("Courses", style=theme.STYLE_FRAME, align="left"))
        table = theme.table(
            "Course", "Requests", "What came back", numbers=("Requests",)
        )
        table.columns[2].overflow = "fold"
        for name, requests, breakdown in outcome.per_course:
            table.add_row(
                Text(name, style=theme.STYLE_COURSE), str(requests), breakdown
            )
        lines.append(table)
    if outcome.record_file is not None and not outcome.rehearsal:
        # A rehearsal's record lives in a scratch directory that is gone by
        # the time this is read.
        lines.append(
            Text(f"Round record: {outcome.record_file}", style=theme.STYLE_DIM)
        )
    if outcome.rehearsal:
        lines.append(
            Text(
                "A rehearsal only. The real academic system is slower, less "
                "predictable, and counts what you send.",
                style=theme.STYLE_WARNING,
            )
        )
    title = "ruccourse rehearsal" if outcome.rehearsal else "ruccourse"
    return theme.frame(Group(*lines), title)


class RunDashboard:
    """The live frame a run is watched through, in place of a log stream.

    Renders a `RunView` and nothing else. Shares its ``Console`` with the
    logging handler, so warnings scroll above the frame instead of tearing
    it; the timeline lines a Round leaves behind go the same way through
    `say`. Disabled (and reduced to a no-op) when the output is not a
    terminal or the user asked for raw logs with --verbose/--debug.
    """

    def __init__(
        self,
        console: Console,
        *,
        enabled: bool,
        clock: Clock | None = None,
    ) -> None:
        self.console = console
        self.clock: Clock = clock or SystemClock()
        self.enabled = enabled and console.is_terminal
        self._live: Live | None = None
        self._frame = 0

    def __enter__(self) -> RunDashboard:
        if self.enabled:
            self._live = Live(
                console=self.console,
                refresh_per_second=4,
                transient=False,
            )
            self._live.__enter__()
        return self

    @contextmanager
    def paused(self) -> Generator[None]:
        """Yield the terminal to something else -- a sign-in prompt, say."""
        live = self._live
        if live is not None:
            live.stop()
        try:
            yield
        finally:
            if live is not None:
                live.start(refresh=True)

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._live is not None:
            self._live.__exit__(exc_type, exc, traceback)
            self._live = None

    def say(self, line: RenderableType) -> None:
        """Leave a line in scrollback above the frame. Nothing when disabled:
        the log stream is saying it already."""
        if self._live is not None:
            self.console.print(line)

    def finish(self, panel: RenderableType) -> None:
        """The run's last word, after the frame has stopped moving."""
        self.console.print(panel)

    def update(self, view: RunView) -> None:
        if self._live is None:
            return
        self._frame = (self._frame + 1) % len(theme.SPINNER_FRAMES)
        self._live.update(self.render(view))
        self.console.set_window_title(window_title(view))

    def render(self, view: RunView) -> RenderableType:
        narrow = self.console.width < NARROW_COLUMNS
        body: list[RenderableType] = [
            self._status(view),
            self._second_line(view),
        ]
        if view.sending or view.bursting:
            body.append(self._rates(view))
        body += [
            Rule("Courses", style=theme.STYLE_FRAME, align="left"),
            self._courses(view, narrow=narrow),
        ]
        if view.rounds and not narrow:
            body.append(Rule("Rounds", style=theme.STYLE_FRAME, align="left"))
            body.append(self._rounds(view))
        frame = Panel(
            Group(*body),
            title=self._title(view),
            title_align="left",
            border_style=theme.STYLE_FRAME,
            padding=(0, 1),
        )
        if not view.wins:
            return frame
        banner = Text.assemble(
            (f" {theme.OK} WON  ", theme.STYLE_OK),
            (", ".join(view.wins), theme.STYLE_OK),
        )
        return Group(banner, frame)

    def _title(self, view: RunView) -> Text:
        return Text.assemble(
            ("ruccourse", theme.STYLE_TITLE),
            (" rehearsal" if view.rehearsal else "", theme.STYLE_WARNING),
            (f" · {_hms(view.now)} local · server {view.offset:+.1f}s", ""),
        )

    def _glyph(self, view: RunView) -> str:
        label = phase_label(view)
        if label in ("PEAK", "SHOULDER", "BURST"):
            return theme.SENDING
        if label == "FINISHED":
            return theme.STOPPED
        return theme.SPINNER_FRAMES[self._frame]

    def status_line(self, view: RunView) -> Text:
        """The one line to read: the Phase and when the next thing happens.
        For a bar of its own, where the frame may have scrolled away."""
        self._frame = (self._frame + 1) % len(theme.SPINNER_FRAMES)
        return self._status(view)

    def _status(self, view: RunView) -> Text:
        """The line to read at two in the morning: what is it doing, and when
        does the next thing happen."""
        label = phase_label(view)
        style = _phase_style(view)
        text = Text.assemble((f"{self._glyph(view)} ", style), (f"{label:<9}", style))
        if label == "FINISHED":
            return text
        if label == "CLOSURE" and view.resume_at is not None:
            left = (view.resume_at - view.now).total_seconds()
            text.append(
                f" reopens {view.resume_at:%H:%M} in {format_countdown(max(left, 0))}"
            )
            if view.next_probe is not None:
                probe = (view.next_probe - view.now).total_seconds()
                text.append(f" · next probe in {format_countdown(max(probe, 0))}")
            return text
        if label == "BURST":
            text.append(" sending at startup, aimed at nothing")
        elif view.release_at is not None:
            left = (view.release_at - view.now).total_seconds()
            if left >= 0:
                text.append(f" release {_hms(view.release_at)} in ")
                text.append(format_countdown(left), style=theme.STYLE_NUMBER)
            else:
                text.append(f" release {_hms(view.release_at)}, ")
                text.append(f"{format_countdown(-left)} ago", style=theme.STYLE_NUMBER)
        if view.activity:
            text.append(f" · {view.activity}…", style=theme.STYLE_WAITING)
        if view.sending or view.bursting:
            text.append(f"   Round {view.round_index}", style=theme.STYLE_DIM)
            text.append(f" · {view.round_sent} sent · {view.inflight} in flight")
        return text

    def _second_line(self, view: RunView) -> Text:
        text = Text()
        if view.session_lost:
            text.append("Session lost", style=theme.STYLE_BLOCKED)
        elif view.session_renewing:
            text.append("Session signing in…", style=theme.STYLE_WARNING)
        elif view.session_checked_at is not None:
            text.append("Session ok", style=theme.STYLE_OK)
            text.append(f", checked {view.session_checked_at:%H:%M}")
        else:
            text.append("Session unchecked", style=theme.STYLE_DIM)
        if view.stop_at is not None:
            text.append(f" · stop {view.stop_at:%H:%M}")
        text.append(
            f" · {view.total_requests} requests in {format_duration(view.elapsed)}"
        )
        return text

    def _rates(self, view: RunView) -> Text:
        return Text.assemble(
            (f"{view.sent_rate:.1f} req/s", theme.STYLE_NUMBER),
            f" sent · {view.accepted_rate:.1f} accepted",
            f" · target {view.target_rate:.1f}",
        )

    def _courses(self, view: RunView, *, narrow: bool) -> Table:
        table = Table(box=None, pad_edge=False, expand=False, show_edge=False)
        table.add_column("#", justify="right", style=theme.STYLE_DIM)
        table.add_column("Course", overflow="fold")
        table.add_column("Sent", justify="right")
        table.add_column("No seats", justify="right")
        table.add_column("Refused", justify="right")
        table.add_column("Undeliv." if narrow else "Undelivered", justify="right")
        table.add_column("Reply" if narrow else "Last reply")
        for row in view.courses:
            # Resolved is not won: a spent quota and a seat both end the
            # asking, and the two used to be painted the same green.
            if row.selected:
                reply = Text(f"{theme.OK} {row.last_reply}", style=theme.STYLE_OK)
            else:
                reply = Text(row.last_reply)
            table.add_row(
                str(row.position),
                Text(row.name, style="" if row.resolved else theme.STYLE_COURSE),
                str(row.sent),
                str(row.no_seats),
                str(row.refused),
                str(row.undelivered),
                reply,
                style=theme.STYLE_DIM if row.resolved and not row.selected else "",
            )
        return table

    def _rounds(self, view: RunView) -> Table:
        table = Table(box=None, pad_edge=False, expand=False, show_edge=False)
        table.add_column("Opened", style=theme.STYLE_DIM)
        table.add_column("Sent", justify="right")
        table.add_column("Peak", justify="right")
        table.add_column("Best", justify="right")
        table.add_column('First non-"no seats"', justify="right")
        table.add_column("Won", justify="right")
        for row in view.rounds:
            table.add_row(
                row.opened_at.strftime("%H:%M"),
                str(row.sent),
                str(row.peak_sent) if row.peak_sent else "—",
                f"{row.best_latency * 1000:.0f}ms" if row.best_latency else "—",
                f"{row.first_notable:+.1f}s" if row.first_notable is not None else "—",
                Text(f"{theme.OK} {row.won}", style=theme.STYLE_OK) if row.won else "—",
            )
        return table
