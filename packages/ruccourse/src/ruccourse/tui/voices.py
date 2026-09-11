"""Voices that land in the transcript instead of on a console."""

from __future__ import annotations

import logging
from collections.abc import Callable, Generator
from contextlib import contextmanager

from rich.console import RenderableType
from rich.text import Text
from ruclogin import Status

from .transcript import ActionBlock

Line = Callable[[RenderableType], None]


class LineVoice:
    """Says everything as a line of its own."""

    def __init__(self, line: Line) -> None:
        self._line = line

    def say(self, text: str) -> None:
        self._line(Text.from_markup(text))

    @contextmanager
    def status(self, text: str) -> Generator[Status]:
        self.say(text)
        yield self

    def update(self, status: str) -> None:
        self.say(status)


class ActionVoice(LineVoice):
    """Says everything under one `⏺` line's `⎿`."""

    def __init__(self, action: ActionBlock) -> None:
        super().__init__(action.note)


class CaptureVoice(ActionVoice):
    """An `ActionVoice` that also hears each course as it is clicked."""

    def captured(self, name: str, *, again: bool) -> None:
        self.say(
            f"already captured {name}" if again else f"[green]captured[/green] {name}"
        )


class LogLineHandler(logging.Handler):
    """Warnings and above, as lines of the transcript."""

    def __init__(self, line: Line) -> None:
        super().__init__(level=logging.WARNING)
        self._line = line

    def emit(self, record: logging.LogRecord) -> None:
        style = "bold red" if record.levelno >= logging.ERROR else "yellow"
        self._line(Text(record.getMessage(), style=style))
