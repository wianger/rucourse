"""The transcript: everything that has happened, newest at the bottom.

Modelled on Claude Code's screen. A command you typed is echoed as `> …`;
each thing the app does is an `⏺` line that spins while it works and
settles when it is done, with its details indented under a `⎿`; the run's
live frame is the last block and keeps updating in place.
"""

from __future__ import annotations

from typing import ClassVar

from rich.console import Group, RenderableType
from rich.padding import Padding
from rich.panel import Panel
from rich.text import Text
from textual.containers import VerticalScroll
from textual.widgets import Static

from .. import theme

ACTION = "⏺"
RESULT = "⎿"
ACCENT = "#d97757"
"""Claude's orange: the prompt marker, the welcome mark, nothing else."""


class Block(Static):
    """One entry of the transcript, updatable in place."""

    DEFAULT_CSS = """
    Block { height: auto; width: 1fr; margin: 0 0 1 0; }
    Block.echo { background: $surface; color: $text-muted; padding: 0 1; }
    """

    def __init__(self, content: RenderableType = "", *, classes: str = "") -> None:
        super().__init__(content, classes=classes)
        self.shown: RenderableType = content
        """What the block shows, for a test to read back."""

    def update(self, content: RenderableType = "") -> None:  # pyright: ignore[reportIncompatibleMethodOverride]
        self.shown = content
        if isinstance(content, Panel):
            # A frame measured for a terminal and drawn in a widget gets its
            # top rule at one width and its sides at another; filling the
            # block is what Claude Code's boxes do anyway.
            content.expand = True
        super().update(content)


class ActionBlock(Block):
    """An `⏺` line that spins until it is told how things went."""

    frames: ClassVar[str] = theme.SPINNER_FRAMES

    def __init__(self, doing: str) -> None:
        super().__init__()
        self.doing = doing
        self.details: list[RenderableType] = []
        self._frame = 0
        self._timer = None
        self._done: Text | None = None

    def on_mount(self) -> None:
        self._timer = self.set_interval(0.1, self._tick)
        self._redraw()

    def _tick(self) -> None:
        self._frame = (self._frame + 1) % len(self.frames)
        self._redraw()

    def note(self, detail: RenderableType) -> None:
        """One more line under the `⎿`."""
        self.details.append(detail)
        self._redraw()

    def finish(self, text: str, *, ok: bool = True) -> None:
        if self._timer is not None:
            self._timer.stop()
        style = theme.STYLE_OK if ok else theme.STYLE_BLOCKED
        self._done = Text.assemble((f"{ACTION} ", style), text)
        self._redraw()

    def _redraw(self) -> None:
        if self._done is not None:
            head: RenderableType = self._done
        else:
            head = Text.assemble(
                (f"{self.frames[self._frame]} ", ACCENT), (f"{self.doing}…", "")
            )
        if not self.details:
            self.update(head)
            return
        tail = [
            Padding(
                Group(
                    *(
                        Text.assemble(
                            (f"{RESULT}  " if i == 0 else "   ", theme.STYLE_DIM), d
                        )
                        if isinstance(d, Text)
                        else d
                        for i, d in enumerate(self.details)
                    )
                ),
                (0, 0, 0, 2),
            )
        ]
        self.update(Group(head, *tail))


class Transcript(VerticalScroll):
    DEFAULT_CSS = """
    Transcript { height: 1fr; padding: 0 1; }
    """

    def add(
        self,
        renderable: RenderableType,
        *,
        echo: bool = False,
        before: Block | None = None,
    ) -> Block:
        """Append a block -- or slip it in above *before*, which is how the
        run's timeline lines stay above its live frame."""
        block = Block(classes="echo" if echo else "")
        block.update(renderable)
        if before is not None and before.is_attached:
            self.mount(block, before=before)
        else:
            self.mount(block)
        self.scroll_end(animate=False)
        return block

    def echo(self, command: str) -> Block:
        return self.add(Text(f"> {command}"), echo=True)

    def action(self, doing: str) -> ActionBlock:
        block = ActionBlock(doing)
        self.mount(block)
        self.scroll_end(animate=False)
        return block

    def say(self, renderable: RenderableType) -> Block:
        return self.add(renderable)


def welcome(version: str, config_dir: str) -> RenderableType:
    """The box Claude Code opens with, in this tool's words."""
    body = Group(
        Text.assemble(
            ("✻ ", ACCENT),
            ("Welcome to ruccourse", theme.STYLE_TITLE),
            (f" v{version}", theme.STYLE_DIM),
        ),
        Text(""),
        Text(
            "Type a command, or / to see them. Start with doctor.",
            style=theme.STYLE_DIM,
        ),
        Text(f"config: {config_dir}", style=theme.STYLE_DIM),
    )
    return theme.frame(body, "")
