"""The run's screen when the screen is a widget, not a terminal."""

from __future__ import annotations

import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from types import TracebackType

from rich.console import Console, RenderableType

from ..clock import Clock
from ..ui import RunDashboard
from ..view import RunView
from ..window import Phase
from .voices import Line

REDRAW_SECONDS = 0.25
"""Four frames a second, as the CLI draws: a rehearsal ticks thousands of
times a second, and every frame costs a layout of the whole transcript."""


class WidgetDashboard(RunDashboard):
    """A `RunDashboard` that draws into two callbacks instead of a `Live`.

    The runner and the reporter see the object they always did -- update,
    say, finish, paused -- and the transcript decides what a frame and a
    line look like.
    """

    def __init__(
        self,
        *,
        clock: Clock,
        frame: Line,
        line: Line,
        bar: Line | None = None,
        watch: Callable[[RunView], None] | None = None,
    ) -> None:
        super().__init__(Console(), enabled=True, clock=clock)
        self._draw_frame = frame
        self._draw_line = line
        self._draw_bar = bar
        self._watch = watch
        """Told every view drawn: the sidebar reads the wins off it."""
        self._last_drawn = 0.0

    def __enter__(self) -> WidgetDashboard:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        return None

    @contextmanager
    def paused(self) -> Generator[None]:
        yield

    def update(self, view: RunView) -> None:
        now = time.monotonic()
        if view.phase is not Phase.FINISHED and now - self._last_drawn < REDRAW_SECONDS:
            return
        self._last_drawn = now
        self._draw_frame(self.render(view))
        if self._draw_bar is not None:
            self._draw_bar(self.status_line(view))
        if self._watch is not None:
            self._watch(view)

    def say(self, line: RenderableType) -> None:
        self._draw_line(line)

    def finish(self, panel: RenderableType) -> None:
        self._draw_frame(panel)
        if self._draw_bar is not None:
            self._draw_bar("")
