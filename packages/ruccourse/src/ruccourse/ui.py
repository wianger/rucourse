from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from types import TracebackType

from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.table import Table
from rich.text import Text

from .clock import Clock, SystemClock
from .course import Course
from .stats import RunStats

SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def format_duration(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h{minutes:02d}m{secs:02d}s"
    if minutes:
        return f"{minutes}m{secs:02d}s"
    return f"{secs}s"


class RunDashboard:
    """A live table of per-course progress, shown in place of a log stream.

    Shares its ``Console`` with the logging handler, so warnings and the
    "selected X" lines still scroll above the table instead of tearing it.
    Disabled (and reduced to a no-op) when the output is not a terminal or the
    user asked for raw logs with --verbose/--debug.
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

    def update(
        self,
        *,
        stats: RunStats,
        courses: list[Course],
        elapsed: float,
        rate: float,
        idle_until: datetime | None,
        clock_offset: float = 0.0,
        idle_label: str = "Idle",
    ) -> None:
        if self._live is None:
            return
        self._frame = (self._frame + 1) % len(SPINNER_FRAMES)
        self._live.update(
            Group(
                self._header(
                    stats, elapsed, rate, idle_until, clock_offset, idle_label
                ),
                self._table(stats, courses),
            )
        )

    def _header(
        self,
        stats: RunStats,
        elapsed: float,
        rate: float,
        idle_until: datetime | None,
        clock_offset: float,
        idle_label: str = "Idle",
    ) -> RenderableType:
        # Only worth the width once it is big enough to move the window.
        skew = f" · clock {clock_offset:+.1f}s" if abs(clock_offset) >= 0.5 else ""
        if idle_until is not None:
            remaining = max(0, int((idle_until - self.clock.now()).total_seconds()))
            return Text.assemble(
                (f"{SPINNER_FRAMES[self._frame]} ", "cyan"),
                (idle_label, "yellow"),
                f" until {idle_until.strftime('%H:%M:%S')} ({remaining}s) · ",
                f"{stats.totals.total_requests} requests in {format_duration(elapsed)}",
                skew,
            )
        sent, accepted, _unproductive_ratio, _worst = stats.rates()
        return Text.assemble(
            (f"{SPINNER_FRAMES[self._frame]} ", "cyan"),
            (f"{sent:.1f} req/s", "bold"),
            f" sent · {accepted:.1f} accepted · target {rate:.1f} · ",
            f"{stats.totals.total_requests} requests in {format_duration(elapsed)}",
            skew,
        )

    def _table(self, stats: RunStats, courses: list[Course]) -> Table:
        table = Table(box=None, pad_edge=False, expand=False)
        table.add_column("Course", overflow="fold")
        table.add_column("Requests", justify="right")
        table.add_column("Unproductive", justify="right")
        table.add_column("Status")
        pending = {course.position for course in courses}
        for position, counter in stats.totals.course_totals.items():
            share = counter.unproductive / counter.total if counter.total else 0.0
            status = stats.totals.last_status.get(position, "")
            table.add_row(
                counter.name,
                str(counter.total),
                f"{share:.0%}",
                Text(status, style="cyan" if position in pending else "bold green"),
            )
        return table
