"""The transcript: everything that has happened, newest at the bottom.

Modelled on Claude Code's screen. A command you typed is echoed as `> …`;
each thing the app does is an `⏺` line that spins while it works and
settles when it is done, its details indented under a `⎿`; the run's live
frame is the last block and keeps updating in place.
"""

from __future__ import annotations

from rich.console import Group, RenderableType
from rich.padding import Padding
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from textual.containers import VerticalScroll
from textual.timer import Timer
from textual.widgets import Static

from .. import theme


class Block(Static):
    """One entry of the transcript, updatable in place.

    A frame drawn for a terminal -- a Rich `Panel` from `theme.frame` -- is
    unwrapped and drawn with the widget's own border instead, so the same
    presenter serves the CLI and the app and the app's boxes follow its
    theme and layout like every other widget.
    """

    DEFAULT_CSS = """
    Block { height: auto; width: 1fr; margin: 0 0 1 0; }
    Block.echo { padding: 0 1; }
    Block.framed {
        border: round ansi_bright_black; border-title-color: ansi_bright_black;
        border-title-style: bold; padding: 0 1;
    }
    Block.framed.accent { border: round #d97757; margin: 0; }
    """

    def __init__(
        self,
        content: RenderableType = "",
        *,
        classes: str = "",
        id: str | None = None,  # noqa: A002 -- Textual's own name for it
    ) -> None:
        super().__init__(classes=classes, id=id)
        self.shown: RenderableType = ""
        """What the block shows, for a test to read back."""
        self.update(content)

    def update(self, content: RenderableType = "") -> None:  # pyright: ignore[reportIncompatibleMethodOverride]
        self.shown = content
        if isinstance(content, Panel):
            self.add_class("framed")
            self.set_class(content.border_style == theme.ACCENT, "accent")
            self.border_title = str(content.title or "")
            content = content.renderable
        else:
            self.remove_class("framed", "accent")
            self.border_title = ""
        super().update(content)


class ActionBlock(Block):
    """An `⏺` line that spins until it is told how things went."""

    def __init__(self, doing: str) -> None:
        super().__init__()
        self.doing = doing
        self.details: list[RenderableType] = []
        self._frame = 0
        self._done: Text | None = None
        self._timer: Timer | None = None

    def on_mount(self) -> None:
        # Finished before it was mounted -- a quick job -- means no spinner.
        if self._done is None:
            self._timer = self.set_interval(0.1, self._tick)

    def _tick(self) -> None:
        self._frame = (self._frame + 1) % len(theme.THINKING_FRAMES)
        self._redraw()

    def note(self, detail: RenderableType) -> None:
        """One more line under the `⎿`."""
        self.details.append(detail)
        self._redraw()

    def finish(self, text: str, *, ok: bool = True) -> None:
        if self._timer is not None:
            self._timer.stop()
        style = theme.STYLE_OK if ok else theme.STYLE_BLOCKED
        self._done = Text.assemble((f"{theme.ACTION} ", style), text)
        self._redraw()

    def _redraw(self) -> None:
        head = self._done or Text.assemble(
            (f"{theme.THINKING_FRAMES[self._frame]} ", theme.ACCENT),
            (f"{self.doing}…", theme.STYLE_DIM),
        )
        if not self.details:
            self.update(head)
            return
        # A grid, so a detail that wraps keeps its indent under the elbow.
        grid = Table.grid(padding=(0, 1))
        grid.add_column(width=2)
        grid.add_column()
        for index, detail in enumerate(self.details):
            lead = Text(theme.RESULT if index == 0 else "", style=theme.STYLE_DIM)
            grid.add_row(lead, detail)
        self.update(Group(head, Padding(grid, (0, 0, 0, 2))))


class Transcript(VerticalScroll):
    DEFAULT_CSS = """
    Transcript {
        height: 1fr; padding: 0 1;
        overflow-x: hidden; overflow-y: auto; scrollbar-size: 0 0;
    }
    """

    def say(self, renderable: RenderableType, *, above: Block | None = None) -> Block:
        """Append a block -- or slip it in above one, which is how a run's
        timeline lines stay above its live frame. One block per line, not
        one growing block: Textual renders only what is on screen."""
        return self._place(Block(renderable), above)

    def echo(self, command: str) -> Block:
        line = Text.assemble(("> ", theme.ACCENT), (command, theme.STYLE_NAME))
        return self._place(Block(line, classes="echo"), None)

    def action(self, doing: str) -> ActionBlock:
        return self._place(ActionBlock(doing), None)

    def _place[B: Block](self, block: B, above: Block | None) -> B:
        if above is not None and above.is_attached:
            self.mount(block, before=above)
        else:
            self.mount(block)
        # After the layout that gives the new block its height, or the
        # scroll stops one block short of the bottom.
        self.call_after_refresh(self.scroll_end, animate=False)
        return block


def welcome(version: str, config_dir: str) -> RenderableType:
    """The box Claude Code opens with, in this tool's words: pinned above
    the transcript, as wide as it, and never scrolled away."""
    body = Group(
        Text.assemble(
            ("✻ ", theme.ACCENT),
            ("Welcome to ruccourse", theme.STYLE_TITLE),
            (f"  v{version}", theme.STYLE_DIM),
        ),
        Text(""),
        Text.assemble(
            ("  run", theme.STYLE_NAME),
            ("     sign in, capture, wait for the seats", theme.STYLE_DIM),
        ),
        Text.assemble(
            ("  /", theme.STYLE_NAME),
            ("       shows everything else", theme.STYLE_DIM),
        ),
        Text.assemble(
            ("  doctor", theme.STYLE_NAME),
            ("  checks the setup first", theme.STYLE_DIM),
        ),
        Text(""),
        Text(f"  config: {config_dir}", style=theme.STYLE_DIM),
    )
    box = theme.frame(body, "")
    box.border_style = theme.ACCENT
    return box
