"""The run's screen when the screen is a widget, not a terminal."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from types import TracebackType

from rich.console import Console, RenderableType
from rich.text import Text
from ruclogin import Status

from ..clock import Clock
from ..ui import RunDashboard
from ..view import RunView

REDRAW_SECONDS = 0.05
"""A rehearsal ticks thousands of times a second; the eye needs twenty."""


class WidgetDashboard(RunDashboard):
    """A `RunDashboard` that draws into callbacks instead of a `Live`.

    The runner and the reporter see the same object they always did --
    update, say, finish, paused -- and the Run screen decides what a frame,
    a line, and the last word look like.
    """

    def __init__(
        self,
        *,
        clock: Clock,
        frame: Callable[[RenderableType], None],
        line: Callable[[RenderableType], None],
    ) -> None:
        super().__init__(Console(), enabled=False, clock=clock)
        self.enabled = True
        self._draw_frame = frame
        self._draw_line = line
        self._last_drawn = 0.0
        self.last_view: RunView | None = None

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
        self.last_view = view
        now = time.monotonic()
        finished = view.phase.name == "FINISHED"
        if not finished and now - self._last_drawn < REDRAW_SECONDS:
            return
        self._last_drawn = now
        self._draw_frame(self.render(view))

    def say(self, line: RenderableType) -> None:
        self._draw_line(line)

    def finish(self, panel: RenderableType) -> None:
        self._draw_frame(panel)


class WidgetVoice:
    """A sign-in's voice, when it lands in the same log as the run's lines."""

    def __init__(self, line: Callable[[RenderableType], None]) -> None:
        self._line = line

    def say(self, text: str) -> None:
        self._line(Text.from_markup(text))

    @contextmanager
    def status(self, text: str) -> Generator[Status]:
        self.say(text)
        yield self

    def update(self, status: str) -> None:
        self.say(status)


class LogLineHandler(logging.Handler):
    """Warnings and above, into the Run screen's log."""

    def __init__(self, line: Callable[[RenderableType], None]) -> None:
        super().__init__(level=logging.WARNING)
        self._line = line

    def emit(self, record: logging.LogRecord) -> None:
        style = "bold red" if record.levelno >= logging.ERROR else "yellow"
        self._line(Text(record.getMessage(), style=style))
