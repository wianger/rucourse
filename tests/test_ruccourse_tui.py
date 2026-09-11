"""The app, driven headless through Textual's pilot."""

from __future__ import annotations

import asyncio
import json
from io import StringIO
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console, RenderableType
from ruccourse.courses import load_courses
from ruccourse.paths import CoursePaths
from ruccourse.settings import load_settings
from ruccourse.tui import RuccourseApp
from ruccourse.tui.courses import CoursesPane
from ruccourse.tui.home import HomePane
from ruccourse.tui.run import RunPane
from ruccourse.tui.settings import SettingsPane
from ruccourse.tui.signin import SignInPane
from textual.widgets import Button, Input, RichLog, Static, Switch, TabbedContent


async def test_the_number_keys_switch_tabs(tmp_path: Path) -> None:
    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test() as pilot:
        assert app.query_one(TabbedContent).active == "home"
        await pilot.press("4")
        assert app.query_one(TabbedContent).active == "run"
        await pilot.press("1")
        assert app.query_one(TabbedContent).active == "home"


async def test_a_rehearsal_runs_on_the_run_screen_and_ends_on_the_panel(
    tmp_path: Path,
) -> None:
    """Nothing captured, so Simulate is on by default and the demonstration
    list is used: the first thing a stranger can do in the app."""
    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.press("4")
        pane = app.query_one(RunPane)
        assert pane.query_one("#simulate", Switch).value is True
        pane.query_one("#until", Input).value = "23:59"
        pane.query_one("#start", Button).press()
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
        await pilot.press("4")
        pane = app.query_one(RunPane)
        pane.query_one("#until", Input).value = "nonsense"
        pane.query_one("#start", Button).press()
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


async def test_sign_in_screen_reports_no_saved_session(tmp_path: Path) -> None:
    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test() as pilot:
        await pilot.press("2")
        pane = app.query_one(SignInPane)
        for _ in range(50):
            if "not checked" not in pane.state_text.plain:
                break
            await asyncio.sleep(0.05)
        assert "none saved" in pane.state_text.plain


async def test_sign_in_screen_signs_in_with_the_form(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ruccourse.tui import signin as signin_module
    from ruclogin import CookieCheck, SessionState

    seen: dict[str, Any] = {}

    class FakeSession:
        def __init__(self, **kwargs: Any) -> None:
            self.voice = kwargs["voice"]

        async def saved_session(self, _domain: str) -> None:
            return None

        async def interactive_login(self, **kwargs: Any) -> dict[str, str]:
            seen.update(kwargs)
            self.voice.say("Complete the single sign-on in the browser window.")
            return {"SESSION": "fresh"}

    async def fake_check(cookies: dict[str, str], _domain: str) -> CookieCheck:
        seen["checked"] = cookies
        return CookieCheck(SessionState.VALID, "Signed in as 2023000000")

    def fake_store(username: str, password: str, **_kwargs: Any) -> None:
        seen["stored"] = (username, password)

    monkeypatch.setattr(signin_module, "LoginSession", FakeSession)
    monkeypatch.setattr(signin_module, "check_cookies_detailed", fake_check)
    monkeypatch.setattr(signin_module, "update_username_and_password", fake_store)

    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test(size=(100, 50)) as pilot:
        await pilot.press("2")
        pane = app.query_one(SignInPane)
        pane.query_one("#username", Input).value = "2023000000"
        pane.query_one("#password", Input).value = "hunter2"
        for _ in range(50):
            if "none saved" in pane.state_text.plain:
                break
            await asyncio.sleep(0.05)
        pane.query_one("#signin", Button).press()
        await pilot.pause()
        for _ in range(50):
            if "Signed in" in pane.state_text.plain:
                break
            await asyncio.sleep(0.05)
        assert seen["stored"] == ("2023000000", "hunter2")
        assert seen["username"] == "2023000000"
        assert seen["checked"] == {"SESSION": "fresh"}
        state = pane.state_text.plain
        assert "Signed in" in state
        assert "2023000000" in state
        log = pane.query_one("#log", RichLog)
        assert any("single sign-on" in line.text for line in log.lines)


def _seed_courses(paths: CoursePaths, *names: str) -> None:
    paths.ensure()
    paths.courses_file.write_text(
        json.dumps([{"ktmc_name": name, "jczy013id": "2026-2027-1"} for name in names]),
        encoding="utf-8",
    )


async def test_courses_screen_reorders_and_removes_the_same_list_the_cli_uses(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    _seed_courses(paths, "算法", "编译", "网络")
    app = RuccourseApp(paths=paths)
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.press("3")
        pane = app.query_one(CoursesPane)
        await pilot.pause()
        assert [course.name for course in pane.courses] == ["算法", "编译", "网络"]
        # Cursor starts on row 0: move 算法 down, then remove what is now first.
        pane.action_move(1)
        await pilot.pause()
        assert [course.name for course in load_courses(paths)] == [
            "编译",
            "算法",
            "网络",
        ]
        pane._table().move_cursor(row=0)  # pyright: ignore[reportPrivateUsage]
        pane.action_remove()
        await pilot.pause()
        assert [course.name for course in load_courses(paths)] == ["算法", "网络"]
        assert [course.position for course in load_courses(paths)] == [0, 1]


async def test_courses_screen_capture_fills_the_list_as_courses_are_clicked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ruccourse.tui import courses as courses_module

    paths = _paths(tmp_path)

    async def fake_collect(*, paths: CoursePaths, voice: Any) -> list[dict[str, Any]]:
        voice.say("Click each course you want exactly once, then close the window.")
        voice.captured("算法", again=False)
        voice.captured("算法", again=True)
        _seed_courses(paths, "算法")
        return [{"ktmc_name": "算法"}]

    monkeypatch.setattr(courses_module, "collect_courses_async", fake_collect)
    app = RuccourseApp(paths=paths)
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.press("3")
        pane = app.query_one(CoursesPane)
        pane.query_one("#capture", Button).press()
        await pilot.pause()
        for _ in range(50):
            if pane.courses:
                break
            await asyncio.sleep(0.05)
        assert [course.name for course in pane.courses] == ["算法"]
        log = pane.query_one("#log", RichLog)
        texts = [line.text for line in log.lines]
        assert any("captured 算法" in text for text in texts)
        assert any("already captured 算法" in text for text in texts)


async def test_home_screen_runs_the_offline_pre_flight_and_points_at_the_next_step(
    tmp_path: Path,
) -> None:
    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test(size=(100, 40)) as pilot:
        pane = app.query_one(HomePane)
        for _ in range(50):
            if pane.report is not None:
                break
            await asyncio.sleep(0.05)
        assert pane.report is not None
        assert not pane.report.sound
        next_step = str(pane.query_one("#next", Static).visual)  # pyright: ignore[reportUnknownMemberType, reportAttributeAccessIssue]
        assert "Sign in (2)" in next_step or "Courses (3)" in next_step
        await pilot.pause()


async def test_settings_screen_saves_with_the_same_validation_as_config_set(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    app = RuccourseApp(paths=paths)
    async with app.run_test(size=(100, 60)) as pilot:
        await pilot.press("5")
        pane = app.query_one(SettingsPane)
        pane.query_one("#field-requests_per_second", Input).value = "3.5"
        pane.query_one("#field-silent", Switch).value = True
        pane.query_one("#save", Button).press()
        await pilot.pause()
        assert "Saved" in pane.status_text.plain
        saved = load_settings(paths)
        assert saved.requests_per_second == 3.5
        assert saved.silent is True

        pane.query_one("#field-round_interval_minutes", Input).value = "7"
        pane.query_one("#save", Button).press()
        await pilot.pause()
        assert "must divide 60" in pane.status_text.plain
        assert load_settings(paths).round_interval_minutes == 5
