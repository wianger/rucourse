"""One screen, like Claude Code's: a transcript, a prompt, a hint line."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import ClassVar

from rich.console import RenderableType
from rich.text import Text
from ruclogin import SessionState
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.events import Key
from textual.message import Message
from textual.widgets import Input, OptionList, Rule, Static
from textual.widgets.option_list import Option

from .. import theme
from ..courses import load_courses
from ..paths import CoursePaths
from .shell import Choice, Shell
from .sidebar import Sidebar
from .transcript import Block, Transcript, welcome

PLACEHOLDER = "run for the whole evening, or / for everything else"
HISTORY_KEPT = 500


def _version() -> str:
    try:
        return version("ruccourse")
    except PackageNotFoundError:
        return "dev"


class Prompt(Vertical):
    """The bordered input Claude Code has, with the slash menu above it.

    Owns two things the rest of the app should not have to know about: the
    menu that opens on `/`, and questions -- while one is pending, the line
    typed answers it instead of being a command, and a password is masked.
    """

    DEFAULT_CSS = """
    Prompt { height: auto; padding: 0 1; }
    Prompt Rule { margin: 0; color: ansi_bright_black; }
    Prompt #menu {
        height: auto; max-height: 12; border: round ansi_bright_black; display: none;
        scrollbar-size: 0 0;
    }
    Prompt #menu.open { display: block; }
    Prompt #line { height: 1; }
    Prompt #mark { width: 2; color: #d97757; text-style: bold; }
    Prompt Input {
        border: none; height: 1; padding: 0; background: transparent; width: 1fr;
    }
    Prompt Input:focus { border: none; }
    Prompt #hint { height: 1; }
    """

    class Submitted(Message):
        """A command line, entered."""

        def __init__(self, line: str) -> None:
            super().__init__()
            self.line = line

    def __init__(
        self,
        *,
        completer: Callable[[str], list[Choice]] | None = None,
        history_file: Path | None = None,
    ) -> None:
        super().__init__()
        self._answer: asyncio.Future[str] | None = None
        self.completer = completer
        self.history_file = history_file
        self.history: list[str] = []
        self._recall = 0
        """How far back in the history the field is showing; 0 is now."""

    def on_mount(self) -> None:
        if self.history_file is not None and self.history_file.exists():
            lines = self.history_file.read_text(encoding="utf-8").splitlines()
            self.history = [line for line in lines if line.strip()][-HISTORY_KEPT:]

    def compose(self) -> ComposeResult:
        yield OptionList(id="menu")
        yield Rule(line_style="heavy")
        with Horizontal(id="line"):
            yield Static(">", id="mark")
            yield Input(placeholder=PLACEHOLDER, id="input")
        yield Rule(line_style="heavy")
        yield Static("", id="hint")

    # -- what the app sees ------------------------------------------------------

    @property
    def field(self) -> Input:
        return self.query_one("#input", Input)

    @property
    def menu(self) -> OptionList:
        return self.query_one("#menu", OptionList)

    def hint(self, text: Text) -> None:
        self.query_one("#hint", Static).update(text)

    @property
    def asking(self) -> bool:
        return self._answer is not None and not self._answer.done()

    def ask(self, question: str, *, password: bool = False) -> asyncio.Future[str]:
        """Turn the prompt into a question; the next line entered answers it."""
        self._answer = asyncio.get_running_loop().create_future()
        self.field.placeholder = question
        self.field.password = password
        self._close_menu()
        return self._answer

    def cancel_question(self) -> None:
        if self.asking:
            assert self._answer is not None
            self._answer.set_result("")
            self._restore()

    def _restore(self) -> None:
        self.field.placeholder = PLACEHOLDER
        self.field.password = False

    def _remember(self, line: str) -> None:
        """Last night's `run --until 08:00` is worth an up-arrow tonight."""
        if self.history_file is None:
            return
        try:
            self.history_file.parent.mkdir(parents=True, exist_ok=True)
            kept = self.history[-HISTORY_KEPT:]
            self.history_file.write_text("\n".join(kept) + "\n", encoding="utf-8")
        except OSError:
            pass
        del line

    # -- the slash menu -----------------------------------------------------------

    @on(Input.Changed, "#input")
    def _filter_menu(self, event: Input.Changed) -> None:
        """The menu opens on `/`, and stays for the arguments that follow."""
        line = event.value
        if self.asking or not line.startswith("/") or self.completer is None:
            self._close_menu()
            return
        choices = self.completer(line)
        self.menu.clear_options()
        self.menu.add_options(
            Option(
                Text.assemble(
                    (choice.label, theme.STYLE_NAME),
                    (f"  {choice.hint}", theme.STYLE_DIM),
                ),
                id=choice.text,
            )
            for choice in choices
        )
        self.menu.set_class(bool(choices), "open")
        if choices:
            self.menu.highlighted = 0

    def _close_menu(self) -> None:
        self.menu.remove_class("open")

    def _exact(self, word: str) -> str | None:
        """The word as typed, if it is already one of the menu's choices."""
        for index in range(self.menu.option_count):
            if self.menu.get_option_at_index(index).id == word:
                return word
        return None

    def _complete(self) -> bool:
        """Put the highlighted choice in for the word being typed."""
        if not self.menu.has_class("open") or self.menu.highlighted is None:
            return False
        option = self.menu.get_option_at_index(self.menu.highlighted)
        line = self.field.value
        head = line[: len(line) - len(line.split(" ")[-1])]
        if not head:
            head = "/"  # the slash that opened the menu stays, for the arguments
        self.field.value = f"{head}{option.id} "
        self.field.cursor_position = len(self.field.value)
        self._close_menu()
        return True

    @on(OptionList.OptionSelected, "#menu")
    def _picked(self) -> None:
        self._complete()
        self.field.focus()

    def on_key(self, event: Key) -> None:
        if self.menu.has_class("open"):
            if event.key == "down":
                self.menu.action_cursor_down()
            elif event.key == "up":
                self.menu.action_cursor_up()
            elif event.key == "tab":
                self._complete()
            else:
                return
            event.stop()
        elif event.key in ("up", "down") and self.history and not self.asking:
            self._recall_history(-1 if event.key == "up" else 1)
            event.stop()
        elif event.key == "ctrl+u":
            self.field.value = ""
            event.stop()

    def _recall_history(self, step: int) -> None:
        """Up and down walk the lines entered before, as a shell does."""
        self._recall = max(0, min(len(self.history), self._recall - step))
        self.field.value = self.history[-self._recall] if self._recall else ""
        self.field.cursor_position = len(self.field.value)

    # -- enter ----------------------------------------------------------------------

    @on(Input.Submitted, "#input")
    def _entered(self, event: Input.Submitted) -> None:
        line = event.value
        if self.asking:
            assert self._answer is not None
            self.field.value = ""
            self._restore()
            self._answer.set_result(line)
            return
        # Enter on a half-typed word completes it; enter again runs the line.
        word = line.split(" ")[-1].lstrip("/")
        if self.menu.has_class("open") and self._exact(word) is None:
            self._complete()
            return
        self._close_menu()
        self.field.value = ""
        if line.strip() and line != (self.history[-1] if self.history else None):
            self.history.append(line)
            self._remember(line)
        self._recall = 0
        self.post_message(self.Submitted(line))


class RuccourseApp(App[None]):
    """Drawn in the terminal's own colours -- its background, transparent or
    not, shows through -- the way a CLI is."""

    TITLE = "ruccourse"
    CSS = """
    Screen { overflow: hidden; scrollbar-size: 0 0; }
    #body { height: 1fr; }
    #left { width: 1fr; height: 1fr; }
    #welcome { margin: 0 1; }
    #run-bar { height: auto; padding: 0 2; display: none; }
    #run-bar.live { display: block; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "stop", "Stop", show=False, priority=True),
        Binding("ctrl+c", "quit", "Quit", show=False, priority=True),
        Binding("ctrl+l", "clear", "Clear", show=False, priority=True),
    ]

    def __init__(self, paths: CoursePaths | None = None) -> None:
        super().__init__()
        self.paths = paths or CoursePaths.create()
        self.paths.ensure()
        self.theme = "textual-ansi"
        self.shell: Shell
        self._session: SessionState | None = None
        self._session_checked = False
        self._doing = ""

    def compose(self) -> ComposeResult:
        with Horizontal(id="body"):
            with Vertical(id="left"):
                # Pinned: the transcript below it is the only thing that scrolls.
                banner = welcome(_version(), str(self.paths.config_file.parent))
                yield Block(banner, id="welcome")
                yield Transcript()
            yield Sidebar(self.paths)
        yield Static("", id="run-bar")
        yield Prompt(
            completer=self._complete,
            history_file=self.paths.log_dir / "history",
        )

    @property
    def prompt(self) -> Prompt:
        return self.query_one(Prompt)

    def on_mount(self) -> None:
        transcript = self.query_one(Transcript)
        self.shell = Shell(
            self.paths,
            transcript,
            questions=self.prompt,
            on_quit=self.exit,
            on_status=self._set_doing,
            run_bar=self._run_bar,
        )
        self.shell.opening()
        self.prompt.field.focus()
        self._refresh_hint()
        self.run_worker(self._check_session(), exclusive=True)

    async def _check_session(self) -> None:
        self._session = await self.shell.session_state()
        self._session_checked = True
        self._refresh_hint()

    def _run_bar(self, line: RenderableType) -> None:
        """What a run is doing right now, pinned above the prompt."""
        bar = self.query_one("#run-bar", Static)
        bar.update(line)
        bar.set_class(bool(line), "live")

    def _set_doing(self, doing: str) -> None:
        self._doing = doing
        self._refresh_hint()

    def _refresh_hint(self) -> None:
        if not self.is_running or not self.query(Prompt):
            # A job cancelled by the app closing still reports in.
            return
        courses = len(load_courses(self.paths))
        hint = Text()
        hint.append(*self._session_words())
        hint.append(
            f" · {courses} course{'s' if courses != 1 else ''}", style=theme.STYLE_DIM
        )
        if self._doing:
            hint.append(f" · {self._doing}", style=theme.ACCENT)
        hint.append(" · ", style=theme.STYLE_DIM)
        hint.append("esc", style=theme.STYLE_NAME)
        hint.append(" stops · ", style=theme.STYLE_DIM)
        hint.append("ctrl+c", style=theme.STYLE_NAME)
        hint.append(" leaves", style=theme.STYLE_DIM)
        self.prompt.hint(hint)

    def on_resize(self) -> None:
        # The sidebar is a luxury the transcript pays for; below ninety
        # columns the transcript needs the room more.
        self.query_one(Sidebar).display = self.size.width >= 90

    def _session_words(self) -> tuple[str, str]:
        if not self._session_checked:
            return "checking session…", theme.STYLE_DIM
        match self._session:
            case SessionState.VALID:
                return "session ok", theme.STYLE_OK
            case SessionState.EXPIRED:
                return "session expired", theme.STYLE_WARNING
            case SessionState.UNREACHABLE:
                return "session unchecked", theme.STYLE_WARNING
            case _:
                return "no session", theme.STYLE_WARNING

    @on(Prompt.Submitted)
    def _run_line(self, event: Prompt.Submitted) -> None:
        self.shell.submit(event.line)
        # A command that changes the course list changes the hint.
        self._refresh_hint()

    def _complete(self, line: str) -> list[Choice]:
        # Through a method, not the shell itself: the shell exists only
        # after the widgets do.
        return self.shell.complete(line)

    def action_clear(self) -> None:
        self.shell.submit("clear")

    def action_stop(self) -> None:
        self.prompt.cancel_question()
        self.shell.stop()


__all__ = ["RuccourseApp"]
