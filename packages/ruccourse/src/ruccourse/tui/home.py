"""The Home screen: the pre-flight, live, and what to do next."""

from __future__ import annotations

import asyncio
from typing import ClassVar

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Static

from .. import theme
from ..clock import ServerClock
from ..paths import CoursePaths
from ..preflight import PreFlight, PreFlightReport
from ..present import checklist
from ..settings import CourseSettings, load_settings
from ..window import RoundWindow


class HomePane(Vertical):
    DEFAULT_CSS = """
    HomePane { padding: 0 1; }
    HomePane #toolbar { height: auto; margin: 1 0; }
    HomePane #toolbar Button { margin-right: 1; }
    HomePane #report { height: auto; width: auto; }
    HomePane #verdict { height: auto; margin: 1 0; }
    HomePane #next { height: auto; color: $text-muted; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [Binding("r", "refresh", "Re-check")]

    def __init__(self, paths: CoursePaths) -> None:
        super().__init__()
        self.paths = paths
        self.report: PreFlightReport | None = None
        self._job: asyncio.Task[None] | None = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="toolbar"):
            yield Button("Check offline", id="offline")
            yield Button("Check with the server", id="online", variant="primary")
        yield Static(Text("Checking…", style=theme.STYLE_WAITING), id="report")
        yield Static("", id="verdict")
        yield Static("", id="next")

    def on_mount(self) -> None:
        self.action_refresh()

    def action_refresh(self) -> None:
        self._start(online=False)

    @on(Button.Pressed, "#offline")
    def _offline(self) -> None:
        self._start(online=False)

    @on(Button.Pressed, "#online")
    def _online(self) -> None:
        self._start(online=True)

    def _start(self, *, online: bool) -> None:
        if self._job is None or self._job.done():
            self._job = asyncio.create_task(self._check(online=online))

    async def _check(self, *, online: bool) -> None:
        self.query_one("#verdict", Static).update(
            Text(
                "Checking with the server…" if online else "Checking…",
                style=theme.STYLE_WAITING,
            )
        )
        try:
            settings = load_settings(self.paths)
            preflight = PreFlight(paths=self.paths, settings=settings)
            report = await preflight.online() if online else preflight.offline()
        except ValueError as exc:
            self.query_one("#report", Static).update("")
            self.query_one("#verdict", Static).update(
                Text(f"{theme.BLOCKED} {exc}", style=theme.STYLE_BLOCKED)
            )
            return
        self.report = report
        self.query_one("#report", Static).update(
            theme.frame(checklist(report), "Pre-flight")
        )
        if report.sound:
            verdict = Text(f"{theme.OK} Ready to run.", style=theme.STYLE_OK)
        else:
            blockers = len(report.blockers)
            verdict = Text(
                f"{theme.BLOCKED} Not ready. {blockers} blocker"
                f"{'s' if blockers != 1 else ''} would waste the whole night.",
                style=theme.STYLE_BLOCKED,
            )
        self.query_one("#verdict", Static).update(verdict)
        self.query_one("#next", Static).update(self._next_step(report, settings))

    @staticmethod
    def _next_step(report: PreFlightReport, settings: CourseSettings) -> str:
        names = {finding.name for finding in report.blockers}
        if "saved session" in names:
            return "Next: Sign in (2)."
        if "courses" in names:
            return "Next: Courses (3), capture in the browser."
        if not report.sound:
            return "Next: fix the blockers above; Settings (5) has the knobs."
        rhythm = RoundWindow(settings, ServerClock()).schedule()
        return (
            f"Rounds: {rhythm}.\nNext: Run (4) -- a rehearsal first, then the "
            "real thing. Checking with the server also asks whether the "
            "session still works."
        )
