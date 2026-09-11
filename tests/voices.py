"""Voices for tests: silent, or remembering what was said."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

from ruclogin import Status


class SilentVoice:
    def say(self, text: str) -> None:
        del text

    @contextmanager
    def status(self, text: str) -> Generator[Status]:
        del text
        yield self

    def update(self, status: str) -> None:
        del status


class RecordingVoice(SilentVoice):
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.names: list[tuple[str, bool]] = []

    def say(self, text: str) -> None:
        self.lines.append(text)

    def update(self, status: str) -> None:
        self.lines.append(status)

    def captured(self, name: str, *, again: bool) -> None:
        self.names.append((name, again))
