"""One screen, like Claude Code's: a transcript, a prompt, a hint line."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from typing import ClassVar

from rich.console import RenderableType
from rich.text import Text
from ruclogin import SessionState
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.widgets import Static

from .. import theme
from ..courses import load_courses
from ..paths import CoursePaths
from .prompt import Prompt
from .shell import Choice, Shell
from .sidebar import Sidebar
from .transcript import Block, Transcript, welcome


def _version() -> str:
    try:
        return version("ruccourse")
    except PackageNotFoundError:
        return "dev"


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
            on_view=self.query_one(Sidebar).watch_run,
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
        try:
            courses = len(load_courses(self.paths))
        except ValueError:
            courses = 0  # the sidebar says what is wrong with the file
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
