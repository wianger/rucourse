"""The one place a colour or a glyph is named.

Every command draws from here, so `doctor` and `run` look like one product
and a change of palette is a change to one file. Theme colours only -- the
sixteen the terminal already has -- so the screen reads on a light background
as well as a dark one, and over SSH from anything.
"""

from __future__ import annotations

from collections.abc import Iterable

from rich.console import RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

OK = "✔"
BLOCKED = "✖"
WARNING = "!"
PENDING = "◌"
SENDING = "●"
CLOSED = "☾"
STOPPED = "■"

SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

# The app's transcript, after Claude Code's: a working line spins through
# the asterisks, settles to a dot, and keeps its details under an elbow.
ACCENT = "#d97757"
THINKING_FRAMES = "·✢✳✶✻✽"
ACTION = "⏺"
RESULT = "⎿"

STYLE_OK = "bold green"
STYLE_BLOCKED = "bold red"
STYLE_WARNING = "yellow"
STYLE_DIM = "dim"
STYLE_TITLE = "bold"
STYLE_FRAME = "bright_black"
STYLE_PEAK = "bold magenta"
STYLE_SENDING = "bold cyan"
STYLE_WAITING = "yellow"
STYLE_NUMBER = "bold"
STYLE_NAME = "bold cyan"
"""A command, a key, a Round: the things one can type or point at."""
STYLE_COURSE = "bold bright_blue"
"""A course's name, wherever it appears."""


def frame(body: RenderableType, title: str) -> Panel:
    """The titled frame every command draws in, so `doctor` and `run` look
    like one product."""
    return Panel(
        body,
        title=Text(title, style=STYLE_TITLE),
        title_align="left",
        border_style=STYLE_FRAME,
        padding=(0, 1),
        expand=False,
    )


def table(*headers: str, numbers: Iterable[str] = ()) -> Table:
    """A plain table: no box, bold headers, numbers right-aligned."""
    grid = Table(box=None, pad_edge=False, show_edge=False, expand=False)
    for header in headers:
        grid.add_column(header, justify="right" if header in numbers else "left")
    return grid


def status(glyph: str, style: str, label: str) -> Text:
    return Text(f"{glyph} {label}", style=style)
