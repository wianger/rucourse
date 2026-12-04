"""The run's screen in a terminal: a Rich `Live` around the frame."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from types import TracebackType

from rich.console import Console, RenderableType
from rich.live import Live

from .clock import Clock, SystemClock
from .frame import render
from .view import RunView


class RunDashboard:
    """The live frame a run is watched through, in place of a log stream.

    Shares its ``Console`` with the logging handler, so warnings scroll above
    the frame instead of tearing it. Disabled (and reduced to a no-op) when the
    output is not a terminal, or for --verbose/--debug.
    """

    def __init__(
        self, console: Console, *, enabled: bool, clock: Clock | None = None
    ) -> None:
        self.console = console
        self.clock: Clock = clock or SystemClock()
        self.enabled = enabled
        self._live: Live | None = None
        self._frame = 0

    def __enter__(self) -> RunDashboard:
        if self.enabled:
            self._live = Live(console=self.console, refresh_per_second=4)
            self._live.__enter__()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._live is not None:
            self._live.__exit__(exc_type, exc, traceback)
            self._live = None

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

    def say(self, line: RenderableType) -> None:
        """Leave a line in scrollback above the frame. Nothing when disabled:
        the log stream is saying it already."""
        if self._live is not None:
            self.console.print(line)

    def update(self, view: RunView) -> None:
        if self._live is not None:
            self._frame += 1
            self._live.update(render(view, tick=self._frame))
