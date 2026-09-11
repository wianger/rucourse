"""The one place a colour or a glyph is named.

Every command draws from here, so `doctor` and `run` look like one product
and a change of palette is a change to one file. Theme colours only -- the
sixteen the terminal already has -- so the screen reads on a light background
as well as a dark one, and over SSH from anything.
"""

from __future__ import annotations

OK = "✔"
BLOCKED = "✖"
WARNING = "!"
PENDING = "◌"
SENDING = "●"
CLOSED = "☾"
STOPPED = "■"

SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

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
