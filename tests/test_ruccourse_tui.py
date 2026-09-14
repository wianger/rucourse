"""The app, driven headless through Textual's pilot: type, enter, read back."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console, RenderableType
from ruccourse.courses import load_courses
from ruccourse.paths import CoursePaths
from ruccourse.settings import load_settings
from ruccourse.tui import RuccourseApp
from ruccourse.tui.transcript import Block, Transcript
from textual.widgets import Input, OptionList, Static

LONG_REHEARSAL = (
    f"simulate --until '{datetime.now() + timedelta(days=1):%Y-%m-%d %H:%M}'"
)
"""A whole day of rehearsal, from now: long enough that the test gets a
look at the run before it ends. A fixed date here rotted into the past and
the rehearsal was over before the test looked."""


def _paths(tmp_path: Path) -> CoursePaths:
    return CoursePaths.create(tmp_path)


def _plain(renderable: RenderableType) -> str:
    console = Console(width=100, record=True, file=StringIO())
    console.print(renderable)
    return console.export_text()


def _seed_courses(paths: CoursePaths, *names: str) -> None:
    paths.ensure()
    paths.courses_file.write_text(
        json.dumps([{"ktmc_name": name, "jczy013id": "2026-2027-1"} for name in names]),
        encoding="utf-8",
    )


def _transcript(app: RuccourseApp) -> str:
    """Everything on screen, top to bottom, as text."""
    blocks = app.query_one(Transcript).query(Block)
    return "\n".join(_plain(block.shown) for block in blocks)


async def _type(app: RuccourseApp, pilot: Any, line: str) -> None:
    field = app.query_one("#input", Input)
    field.value = line
    await pilot.press("enter")
    await pilot.pause()


async def _busy(app: RuccourseApp) -> None:
    """Wait until a job has started; a loaded machine takes its time."""
    for _ in range(100):
        if app.shell.busy:
            return
        await asyncio.sleep(0.05)
    raise AssertionError("no job started")


async def _settled(app: RuccourseApp, seconds: float = 20.0) -> None:
    for _ in range(int(seconds / 0.05)):
        if not app.shell.busy and not app.prompt.asking:
            return
        await asyncio.sleep(0.05)


async def test_opens_on_a_welcome_and_help_lists_the_commands(tmp_path: Path) -> None:
    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test(size=(100, 40)) as pilot:
        assert "Welcome to ruccourse" in _plain(app.query_one("#welcome", Block).shown)
        await _type(app, pilot, "help")
        await _settled(app)
        text = _transcript(app)
        assert "> help" in text
        for name in ("doctor", "login", "collect", "simulate", "run"):
            assert name in text


async def test_the_slash_menu_completes_a_command(tmp_path: Path) -> None:
    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test(size=(100, 40)) as pilot:
        field = app.query_one("#input", Input)
        field.focus()
        await pilot.press("/", "d", "o")
        menu = app.query_one("#menu", OptionList)
        assert menu.has_class("open")
        assert menu.option_count == 1
        await pilot.press("tab")
        assert field.value == "/doctor "


async def test_doctor_prints_the_checklist_and_a_verdict(tmp_path: Path) -> None:
    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test(size=(100, 40)) as pilot:
        await _type(app, pilot, "doctor")
        await _settled(app)
        text = _transcript(app)
        assert "Pre-flight" in text
        assert "Not ready" in text
        assert "ruccourse collect" in text


async def test_a_rehearsal_runs_in_the_transcript_and_ends_on_the_panel(
    tmp_path: Path,
) -> None:
    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test(size=(100, 40)) as pilot:
        await _type(app, pilot, "simulate --until 23:59")
        await _settled(app)
        text = _transcript(app)
        assert "Rehearsing" in text
        assert "Round 1" in text
        assert "Stopped" in text
        assert "Demonstration Course" in text


async def test_esc_stops_a_run(tmp_path: Path) -> None:
    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test(size=(100, 40)) as pilot:
        await _type(app, pilot, LONG_REHEARSAL)
        await _busy(app)
        await pilot.press("escape")
        await _settled(app)
        assert "interrupted" in _transcript(app)


async def test_login_asks_for_credentials_in_the_transcript(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ruccourse.tui import shell as commands_module
    from ruclogin import CookieCheck, SessionState

    seen: dict[str, Any] = {}

    class FakeSession:
        def __init__(self, **kwargs: Any) -> None:
            self.voice = kwargs.get("voice")

        async def saved_session(self, _domain: str) -> None:
            return None

        async def interactive_login(self, **kwargs: Any) -> dict[str, str]:
            seen.update(kwargs)
            assert self.voice is not None
            self.voice.say("Complete the single sign-on in the browser window.")
            return {"SESSION": "fresh"}

    async def fake_check(_cookies: dict[str, str], _domain: str) -> CookieCheck:
        return CookieCheck(SessionState.VALID, "Signed in as 2023000000")

    def fake_store(username: str, password: str, **_kwargs: Any) -> None:
        seen["stored"] = (username, password)

    monkeypatch.setattr(commands_module, "LoginSession", FakeSession)
    monkeypatch.setattr(commands_module, "check_cookies_detailed", fake_check)
    monkeypatch.setattr(commands_module, "update_username_and_password", fake_store)

    def nothing_stored(_paths: object) -> tuple[str, str]:
        return "", ""

    monkeypatch.setattr(commands_module, "get_username_and_password", nothing_stored)

    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test(size=(100, 40)) as pilot:
        await _type(app, pilot, "login")
        await pilot.pause(0.3)
        assert app.prompt.asking
        assert app.query_one("#input", Input).placeholder == "Student number"
        await _type(app, pilot, "2023000000")
        await pilot.pause(0.3)
        assert app.query_one("#input", Input).password is True
        await _type(app, pilot, "hunter2")
        await _settled(app)
        text = _transcript(app)
        assert seen["stored"] == ("2023000000", "hunter2")
        assert seen["username"] == "2023000000"
        assert "hunter2" not in text  # the password is never echoed
        assert "single sign-on" in text
        assert "Signed in — Signed in as 2023000000" in text


async def test_courses_move_and_remove_edit_the_list_the_cli_uses(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    _seed_courses(paths, "算法", "编译", "网络")
    app = RuccourseApp(paths=paths)
    async with app.run_test(size=(100, 40)) as pilot:
        await _type(app, pilot, "courses move 1 2")
        await _settled(app)
        assert [c.name for c in load_courses(paths)] == ["编译", "算法", "网络"]
        await _type(app, pilot, "courses remove 1")
        await _settled(app)
        assert [c.name for c in load_courses(paths)] == ["算法", "网络"]
        assert "Removed 编译" in _transcript(app)


async def test_collect_lands_each_click_under_the_action(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ruccourse.tui import shell as commands_module

    paths = _paths(tmp_path)

    async def fake_collect(
        *, paths: CoursePaths, replace: bool, voice: Any
    ) -> list[dict[str, Any]]:
        assert replace is False
        voice.captured("算法", again=False)
        voice.captured("算法", again=True)
        _seed_courses(paths, "算法")
        return [{"ktmc_name": "算法"}]

    monkeypatch.setattr(commands_module, "collect_courses_async", fake_collect)
    app = RuccourseApp(paths=paths)
    async with app.run_test(size=(100, 40)) as pilot:
        await _type(app, pilot, "collect")
        await _settled(app)
        text = _transcript(app)
        assert "captured 算法" in text
        assert "already captured 算法" in text
        assert "1 course(s) on the list" in text
        assert "1  算法" in text


async def test_config_sets_with_the_cli_validation(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    app = RuccourseApp(paths=paths)
    async with app.run_test(size=(100, 40)) as pilot:
        await _type(app, pilot, "config requests_per_second 3.5")
        await _settled(app)
        assert load_settings(paths).requests_per_second == 3.5
        await _type(app, pilot, "config round_interval_minutes 7")
        await _settled(app)
        assert "must divide 60" in _transcript(app)
        assert load_settings(paths).round_interval_minutes == 5


async def test_an_unknown_word_points_at_the_menu(tmp_path: Path) -> None:
    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test(size=(100, 40)) as pilot:
        await _type(app, pilot, "frobnicate")
        await _settled(app)
        assert "Unknown command 'frobnicate'" in _transcript(app)


async def test_up_and_down_recall_earlier_lines(tmp_path: Path) -> None:
    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test(size=(100, 40)) as pilot:
        await _type(app, pilot, "help")
        await _type(app, pilot, "paths")
        await _settled(app)
        field = app.query_one("#input", Input)
        field.focus()
        await pilot.press("up")
        assert field.value == "paths"
        await pilot.press("up")
        assert field.value == "help"
        await pilot.press("down")
        assert field.value == "paths"
        await pilot.press("down")
        assert field.value == ""


async def test_run_signs_in_and_captures_first_when_those_are_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One word for the whole evening: whatever is missing is done first,
    and a step that fails stops the rest."""
    from ruccourse.tui import shell as shell_module

    steps: list[str] = []

    async def fake_login(_self: Any, _args: list[str]) -> None:
        steps.append("login")

    async def fake_collect(_self: Any, _args: list[str]) -> None:
        steps.append("collect")
        msg = "the browser was closed before a course was clicked"
        raise RuntimeError(msg)

    async def no_session(_self: Any) -> None:
        return None

    monkeypatch.setattr(shell_module.Shell, "login", fake_login)
    monkeypatch.setattr(shell_module.Shell, "collect", fake_collect)
    monkeypatch.setattr(shell_module.Shell, "session_state", no_session)

    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test(size=(100, 40)) as pilot:
        await _type(app, pilot, "run --yes")
        await _settled(app)
        assert steps == ["login", "collect"]
        text = _transcript(app)
        assert "No working session, so first:" in text
        assert "No courses captured, so next:" in text
        assert "closed before a course was clicked" in text
        assert "Pre-flight" not in text


async def test_the_sidebar_lists_what_is_wanted_and_what_was_won(
    tmp_path: Path,
) -> None:
    from datetime import datetime

    from ruccourse.courses import remember_selected
    from ruccourse.tui.sidebar import Sidebar

    paths = _paths(tmp_path)
    _seed_courses(paths, "算法", "编译")
    remember_selected(paths, "高等数学", datetime(2026, 9, 12, 0, 5))
    app = RuccourseApp(paths=paths)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        text = _plain(app.query_one(Sidebar).render_lists())
        assert "◌ 算法  1" in text
        assert "◌ 编译  2" in text
        assert "✔ 高等数学  09-12 00:05" in text


async def test_a_run_has_a_status_bar_of_its_own_above_the_prompt(
    tmp_path: Path,
) -> None:
    """The frame in the transcript scrolls away under the timeline; the bar
    never does, and goes when the run does."""
    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test(size=(100, 40)) as pilot:
        bar = app.query_one("#run-bar", Static)
        assert not bar.has_class("live")
        await _type(app, pilot, LONG_REHEARSAL)
        for _ in range(100):
            if bar.has_class("live"):
                break
            await asyncio.sleep(0.05)
        assert bar.has_class("live")
        await pilot.press("escape")
        await _settled(app)
        assert not bar.has_class("live")


async def test_quick_commands_work_while_a_run_is_on(tmp_path: Path) -> None:
    """Reading the list or the settings mid-run is fine; a second run is not."""
    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test(size=(100, 40)) as pilot:
        await _type(app, pilot, LONG_REHEARSAL)
        await _busy(app)
        app.shell.submit("help")
        app.shell.submit("simulate")
        await asyncio.sleep(0.3)
        text = _transcript(app)
        assert "Rehearse a night in seconds" in text  # help answered
        assert "Something is running" in text  # a second run did not
        await pilot.press("escape")
        await _settled(app)


async def test_the_menu_completes_arguments_too(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _seed_courses(paths, "算法", "编译")
    app = RuccourseApp(paths=paths)
    async with app.run_test(size=(100, 40)) as pilot:
        field = app.query_one("#input", Input)
        field.focus()
        await pilot.press("/", "c", "o", "n", "f", "tab")
        assert field.value == "/config "
        menu = app.query_one("#menu", OptionList)
        assert menu.has_class("open")
        assert menu.get_option_at_index(0).id == "requests_per_second"
        await pilot.press("r", "o", "u", "n", "d", "_", "i", "tab")
        assert field.value == "/config round_interval_minutes "
        field.value = "/courses remove "
        await pilot.pause()
        assert [menu.get_option_at_index(i).id for i in range(menu.option_count)] == [
            "1",
            "2",
        ]


async def test_history_survives_a_restart_and_question_mark_is_help(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    app = RuccourseApp(paths=paths)
    async with app.run_test(size=(100, 40)) as pilot:
        await _type(app, pilot, "paths")
        await _settled(app)
    assert (paths.log_dir / "history").read_text(encoding="utf-8") == "paths\n"
    app = RuccourseApp(paths=paths)
    async with app.run_test(size=(100, 40)) as pilot:
        field = app.query_one("#input", Input)
        field.focus()
        await pilot.press("up")
        assert field.value == "paths"
        await pilot.press("ctrl+u")
        assert field.value == ""
        await _type(app, pilot, "?")
        await _settled(app)
        assert "This list" in _transcript(app)


async def test_the_sidebar_ticks_a_win_as_it_happens(tmp_path: Path) -> None:
    """A rehearsal's win never reaches selected.json -- that is the scratch
    directory's -- but the sidebar shows it, and says it was a rehearsal."""
    from ruccourse.tui.sidebar import Sidebar

    app = RuccourseApp(paths=_paths(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await _type(app, pilot, LONG_REHEARSAL)
        sidebar = app.query_one(Sidebar)
        for _ in range(200):
            if sidebar.live_wins:
                break
            await asyncio.sleep(0.1)
        await pilot.press("escape")
        await _settled(app)
        text = _plain(sidebar.render_lists())
        assert "✔ Demonstration Course" in text
        assert "rehearsal" in text


async def test_a_broken_course_file_is_said_on_screen_not_a_crash(
    tmp_path: Path,
) -> None:
    """The sidebar re-reads the list twice a second; an exception there
    would close the app on the one night the file matters."""
    paths = _paths(tmp_path)
    paths.ensure()
    paths.courses_file.write_text("[{", encoding="utf-8")
    app = RuccourseApp(paths=paths)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(0.7)
        from ruccourse.tui.sidebar import Sidebar

        assert "unreadable" in _plain(app.query_one(Sidebar).render_lists())
        assert app.is_running
