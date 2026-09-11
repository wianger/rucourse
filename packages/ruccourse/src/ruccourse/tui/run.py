"""The Run screen: the reason the app exists."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from tempfile import TemporaryDirectory

import typer
from rich.console import RenderableType
from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, RichLog, Static, Switch

from .. import theme
from ..clock import SystemClock
from ..commands import parse_until
from ..courses import load_courses, load_headers
from ..paths import CoursePaths
from ..preflight import PreFlight
from ..present import checklist
from ..runner import CourseRunner
from ..settings import load_settings
from ..simulation import FakeClock, demo_courses, plausible_system, run_simulation
from .dashboard import LogLineHandler, WidgetDashboard, WidgetVoice

RISK = (
    "Students have been penalised for using automated course selection "
    "tools. If you cannot assess that risk yourself, stop here."
)


class RiskModal(ModalScreen[bool]):
    """The same confirmation `ruccourse run` asks for, as a dialog."""

    DEFAULT_CSS = """
    RiskModal { align: center middle; }
    RiskModal > Vertical {
        width: 64; height: auto; padding: 1 2;
        border: round $warning; background: $surface;
    }
    RiskModal Horizontal { height: auto; align: right middle; }
    RiskModal Button { margin-left: 1; }
    """

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(RISK)
            with Horizontal():
                yield Button("Stop here", id="no")
                yield Button("I understand the risk", id="yes", variant="warning")

    @on(Button.Pressed)
    def _answer(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")


class RunPane(Vertical):
    """Options, the frame, the log, and one button."""

    DEFAULT_CSS = """
    RunPane #options { height: auto; padding: 0 1; }
    RunPane #options Label { margin: 1 1 0 0; }
    RunPane #options Input { width: 22; }
    RunPane #frame { height: auto; width: auto; padding: 0 1; }
    RunPane #log { height: 1fr; border-top: solid $panel; }
    """

    def __init__(self, paths: CoursePaths) -> None:
        super().__init__()
        self.paths = paths
        self._run_task: asyncio.Task[None] | None = None
        self.shown: RenderableType = ""
        """What the frame shows right now, for a test to read."""

    def compose(self) -> ComposeResult:
        with Horizontal(id="options"):
            yield Label("Simulate")
            yield Switch(id="simulate", value=not load_courses(self.paths))
            yield Label("Burst")
            yield Switch(id="burst")
            yield Label("Stop at")
            yield Input(placeholder="HH:MM or date HH:MM", id="until")
            yield Button("Start", id="start", variant="success")
        yield Static(
            Text("Nothing running. Start a rehearsal to see the screen.", style="dim"),
            id="frame",
        )
        yield RichLog(id="log", wrap=True, markup=False)

    # -- what the dashboard draws into ------------------------------------

    def _frame(self, renderable: RenderableType) -> None:
        self.shown = renderable
        self.query_one("#frame", Static).update(renderable)

    def _line(self, renderable: RenderableType) -> None:
        self.query_one("#log", RichLog).write(renderable)

    # -- the button -------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._run_task is not None and not self._run_task.done()

    @on(Button.Pressed, "#start")
    async def _toggle(self) -> None:
        if self.running:
            assert self._run_task is not None
            self._run_task.cancel()
            return
        self._run_task = asyncio.create_task(self._start())

    async def _start(self) -> None:
        button = self.query_one("#start", Button)
        try:
            until = parse_until(self.query_one("#until", Input).value or None)
        except (ValueError, typer.BadParameter) as exc:
            self._line(Text(str(exc), style=theme.STYLE_BLOCKED))
            return
        simulate = self.query_one("#simulate", Switch).value
        burst = self.query_one("#burst", Switch).value
        if not simulate:
            settings = load_settings(self.paths)
            report = await PreFlight(paths=self.paths, settings=settings).online()
            if not report.sound:
                self._frame(theme.frame(checklist(report), "Pre-flight"))
                self._line(
                    Text(
                        f"Not ready: {len(report.blockers)} blocker(s) would waste "
                        "the whole night.",
                        style=theme.STYLE_BLOCKED,
                    )
                )
                return
            accepted: bool = await self.app.push_screen_wait(RiskModal())  # pyright: ignore[reportUnknownMemberType]
            if not accepted:
                return
        button.label = "Stop"
        button.variant = "error"
        self.query_one("#log", RichLog).clear()
        handler = LogLineHandler(self._line)
        logging.getLogger().addHandler(handler)
        try:
            if simulate:
                await self._rehearse(deadline=until)
            else:
                await self._run_for_real(burst=burst, deadline=until)
        except asyncio.CancelledError:
            self._line(Text("Stopped.", style=theme.STYLE_DIM))
        except Exception as exc:
            self._line(Text(str(exc), style=theme.STYLE_BLOCKED))
        finally:
            logging.getLogger().removeHandler(handler)
            button.label = "Start"
            button.variant = "success"

    async def _run_for_real(self, *, burst: bool, deadline: datetime | None) -> None:
        dashboard = WidgetDashboard(
            clock=SystemClock(), frame=self._frame, line=self._line
        )
        runner = CourseRunner.create(
            paths=self.paths,
            dashboard=dashboard,
            deadline=deadline,
            voice=WidgetVoice(self._line),
        )
        await runner.run(burst=burst)

    async def _rehearse(self, *, deadline: datetime | None) -> None:
        settings = load_settings(self.paths)
        captured = bool(load_courses(self.paths))
        courses = load_courses(self.paths) or demo_courses()
        clock = FakeClock(datetime.now().replace(microsecond=0))
        for_seconds = (
            (deadline - clock.now()).total_seconds()
            if deadline is not None
            else 3 * settings.round_interval_minutes * 60
        )
        which = "your captured courses" if captured else "a demonstration list"
        self._line(
            Text(
                f"Rehearsing {for_seconds / 60:.0f} minutes against a fake academic "
                f"system with {which}. Nothing reaches the university.",
                style=theme.STYLE_DIM,
            )
        )
        dashboard = WidgetDashboard(clock=clock, frame=self._frame, line=self._line)
        with TemporaryDirectory(prefix="ruccourse-simulate-") as scratch:
            await run_simulation(
                paths=CoursePaths.create(scratch),
                settings=settings,
                courses=courses,
                clock=clock,
                system=plausible_system(clock, courses, settings=settings),
                for_seconds=for_seconds,
                headers=load_headers(self.paths) if captured else None,
                dashboard=dashboard,
                voice=WidgetVoice(self._line),
            )
