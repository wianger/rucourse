"""The run's screen in a terminal: a Rich `Live` around the frame."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from types import TracebackType

from rich.console import Console, RenderableType
from rich.live import Live
from rich.text import Text

from .clock import Clock, SystemClock
from .frame import render, status_line, window_title
from .view import RunView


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
        self.enabled = enabled
        """Drawing at all. The CLI turns it off for --verbose and where there
        is no terminal to draw on; a subclass that draws elsewhere leaves it."""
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
        self._frame += 1
        self._live.update(self.render(view))
        self.console.set_window_title(window_title(view))

    def render(self, view: RunView) -> RenderableType:
        return render(view, tick=self._frame, width=self.console.width)

    def status_line(self, view: RunView) -> Text:
        """For a bar of its own, where the frame may have scrolled away."""
        self._frame += 1
        return status_line(view, tick=self._frame)
