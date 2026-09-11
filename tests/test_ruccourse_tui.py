"""The app, driven headless through Textual's pilot."""

from __future__ import annotations

import asyncio
from io import StringIO
from pathlib import Path

from rich.console import Console, RenderableType
from ruccourse.paths import CoursePaths
from ruccourse.tui import RuccourseApp
from ruccourse.tui.run import RunPane
from textual.widgets import Button, Input, RichLog, Switch, TabbedContent


async def test_the_number_keys_switch_tabs(tmp_path: Path) -> None:
    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test() as pilot:
        assert app.query_one(TabbedContent).active == "run"
        await pilot.press("1")
        assert app.query_one(TabbedContent).active == "home"
        await pilot.press("4")
        assert app.query_one(TabbedContent).active == "run"


async def test_a_rehearsal_runs_on_the_run_screen_and_ends_on_the_panel(
    tmp_path: Path,
) -> None:
    """Nothing captured, so Simulate is on by default and the demonstration
    list is used: the first thing a stranger can do in the app."""
    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test(size=(100, 40)) as pilot:
        pane = app.query_one(RunPane)
        assert pane.query_one("#simulate", Switch).value is True
        pane.query_one("#until", Input).value = "23:59"
        await pilot.click("#start")
        await pilot.pause()
        for _ in range(200):
            if not pane.running:
                break
            await asyncio.sleep(0.1)
        assert not pane.running
        frame = _plain(pane.shown)
        assert "Stopped" in frame
        assert "Demonstration Course" in frame
        assert str(pane.query_one("#start", Button).label) == "Start"
        log = pane.query_one("#log", RichLog)
        assert any("Round 1" in line.text for line in log.lines)


async def test_a_bad_stop_time_is_said_not_raised(tmp_path: Path) -> None:
    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test() as pilot:
        pane = app.query_one(RunPane)
        pane.query_one("#until", Input).value = "nonsense"
        await pilot.click("#start")
        await pilot.pause()
        for _ in range(50):
            if not pane.running:
                break
            await asyncio.sleep(0.05)
        log = pane.query_one("#log", RichLog)
        assert any("nonsense" in line.text for line in log.lines)


def _paths(tmp_path: Path) -> CoursePaths:
    return CoursePaths.create(tmp_path)


def _plain(renderable: RenderableType) -> str:
    console = Console(width=100, record=True, file=StringIO())
    console.print(renderable)
    return console.export_text()
