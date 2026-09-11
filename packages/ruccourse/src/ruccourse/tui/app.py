"""One screen, like Claude Code's: a transcript, a prompt, a hint line."""

from __future__ import annotations

import asyncio
from importlib.metadata import PackageNotFoundError, version
from typing import ClassVar

from rich.text import Text
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Vertical
from textual.widgets import Input, OptionList, Rule, Static
from textual.widgets.option_list import Option

from .. import theme
from ..courses import load_courses
from ..paths import CoursePaths
from .commands import COMMANDS, Asker, Shell, session_state_line
from .transcript import ACCENT, Transcript, welcome


def _version() -> str:
    try:
        return version("ruccourse")
    except PackageNotFoundError:
        return "dev"


class Prompt(Vertical):
    """The bordered input Claude Code has: a rule, `> …`, a rule, a hint."""

    DEFAULT_CSS = """
    Prompt { height: auto; padding: 0 1; }
    Prompt Rule { margin: 0; color: $text-muted; }
    Prompt #menu { height: auto; max-height: 12; border: round $panel; display: none; }
    Prompt #menu.open { display: block; }
    Prompt #line { height: 1; }
    Prompt #mark { width: 2; color: #d97757; text-style: bold; }
    Prompt Input {
        border: none; height: 1; padding: 0; background: transparent; width: 1fr;
    }
    Prompt Input:focus { border: none; }
    Prompt #hint { color: $text-muted; height: 1; }
    """

    def compose(self) -> ComposeResult:
        yield OptionList(id="menu")
        yield Rule(line_style="heavy")
        from textual.containers import Horizontal

        with Horizontal(id="line"):
            yield Static(">", id="mark")
            yield Input(placeholder="Type a command, / for the list", id="input")
        yield Rule(line_style="heavy")
        yield Static("", id="hint")


class RuccourseApp(App[None]):
    TITLE = "ruccourse"
    CSS = """
    Screen { background: $background; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "stop", "Stop", show=False, priority=True),
        Binding("ctrl+c", "quit", "Quit", show=False, priority=True),
    ]

    def __init__(self, paths: CoursePaths | None = None) -> None:
        super().__init__()
        self.paths = paths or CoursePaths.create()
        self.paths.ensure()
        self.asker = Asker()
        self.shell: Shell
        self._status = ""

    def compose(self) -> ComposeResult:
        yield Transcript(id="transcript")
        yield Prompt()

    @property
    def transcript(self) -> Transcript:
        return self.query_one(Transcript)

    def on_mount(self) -> None:
        self.shell = Shell(
            self.paths,
            self.transcript,
            asker=self.asker,
            on_quit=self.exit,
            on_status=self.set_status,
        )
        self.transcript.say(welcome(_version(), str(self.paths.config_file.parent)))
        self.query_one("#input", Input).focus()
        self.set_status("")
        self.run_worker(self._session_state(), exclusive=True)
        self.set_interval(0.2, self._refresh_prompt)

    async def _session_state(self) -> None:
        state = await session_state_line(self.paths)
        self._session = state
        self.set_status(self._status)

    _session = "checking session…"

    def set_status(self, status: str) -> None:
        self._status = status
        if not self.is_running or not self.query("#hint"):
            # A job cancelled by the app closing still reports in; there is
            # nothing left to report to.
            return
        courses = len(load_courses(self.paths))
        parts = [self._session, f"{courses} course{'s' if courses != 1 else ''}"]
        if status:
            parts.append(status)
        parts.append("/ for commands · ctrl+c to quit")
        self.query_one("#hint", Static).update(
            Text(" · ".join(parts), style=theme.STYLE_DIM)
        )

    def _refresh_prompt(self) -> None:
        """The prompt asks the question while one is pending."""
        field = self.query_one("#input", Input)
        if self.asker.waiting:
            field.placeholder = self.asker.question
            field.password = self.asker.password
        else:
            field.placeholder = "Type a command, / for the list"
            field.password = False

    # -- the slash menu -----------------------------------------------------

    @on(Input.Changed, "#input")
    def _menu(self, event: Input.Changed) -> None:
        menu = self.query_one("#menu", OptionList)
        text = event.value
        if not text.startswith("/") or self.asker.waiting:
            menu.remove_class("open")
            return
        needle = text[1:].split(" ")[0]
        menu.clear_options()
        matches = [c for c in COMMANDS if c.name.startswith(needle)]
        for command in matches:
            menu.add_option(
                Option(
                    Text.assemble(
                        (f"/{command.usage}", theme.STYLE_TITLE),
                        (f"  {command.summary}", theme.STYLE_DIM),
                    ),
                    id=command.name,
                )
            )
        menu.set_class(bool(matches), "open")
        if matches:
            menu.highlighted = 0

    @on(OptionList.OptionSelected, "#menu")
    def _pick(self, event: OptionList.OptionSelected) -> None:
        field = self.query_one("#input", Input)
        field.value = f"{event.option.id} "
        field.cursor_position = len(field.value)
        self.query_one("#menu", OptionList).remove_class("open")
        field.focus()

    def on_key(self, event: object) -> None:
        from textual.events import Key

        assert isinstance(event, Key)
        menu = self.query_one("#menu", OptionList)
        if not menu.has_class("open"):
            return
        if event.key in ("down", "up"):
            if event.key == "down":
                menu.action_cursor_down()
            else:
                menu.action_cursor_up()
            event.stop()
        elif event.key == "tab" and menu.highlighted is not None:
            option = menu.get_option_at_index(menu.highlighted)
            field = self.query_one("#input", Input)
            field.value = f"{option.id} "
            field.cursor_position = len(field.value)
            menu.remove_class("open")
            event.stop()

    # -- submit -------------------------------------------------------------

    @on(Input.Submitted, "#input")
    def _submit(self, event: Input.Submitted) -> None:
        menu = self.query_one("#menu", OptionList)
        field = self.query_one("#input", Input)
        if (
            menu.has_class("open")
            and menu.highlighted is not None
            and event.value.startswith("/")
        ):
            option = menu.get_option_at_index(menu.highlighted)
            typed = event.value[1:].split(" ")[0]
            if option.id != typed:
                field.value = f"{option.id} "
                field.cursor_position = len(field.value)
                menu.remove_class("open")
                return
        menu.remove_class("open")
        field.value = ""
        self.shell.submit(event.value)
        # A command that changes the course list changes the hint.
        self.set_status(self._status)

    def action_stop(self) -> None:
        self.shell.stop()


__all__ = ["ACCENT", "RuccourseApp", "asyncio"]
