from __future__ import annotations

from typing import ClassVar

from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.widgets import Footer, Header, Static, TabbedContent, TabPane

from ..paths import CoursePaths
from .courses import CoursesPane
from .run import RunPane
from .signin import SignInPane

TABS = ("home", "signin", "courses", "run", "settings")


class RuccourseApp(App[None]):
    """One window, five tabs: Home, Sign in, Courses, Run, Settings."""

    TITLE = "ruccourse"
    CSS = """
    TabbedContent { height: 1fr; }
    TabPane { padding: 0; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("1", "tab('home')", "Home"),
        Binding("2", "tab('signin')", "Sign in"),
        Binding("3", "tab('courses')", "Courses"),
        Binding("4", "tab('run')", "Run"),
        Binding("5", "tab('settings')", "Settings"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self, paths: CoursePaths | None = None) -> None:
        super().__init__()
        self.paths = paths or CoursePaths.create()
        self.paths.ensure()

    def compose(self) -> ComposeResult:
        yield Header()
        with TabbedContent(initial="run"):
            with TabPane("Home", id="home"):
                yield Static("Home: coming in a later stage.")
            with TabPane("Sign in", id="signin"):
                yield SignInPane(self.paths)
            with TabPane("Courses", id="courses"):
                yield CoursesPane(self.paths)
            with TabPane("Run", id="run"):
                yield RunPane(self.paths)
            with TabPane("Settings", id="settings"):
                yield Static("Settings: coming in a later stage.")
        yield Footer()

    def action_tab(self, tab: str) -> None:
        self.query_one(TabbedContent).active = tab
