"""The Sign in screen: the same flow as `ruccourse login`, as a form."""

from __future__ import annotations

import asyncio
from typing import cast

from rich.console import RenderableType
from rich.text import Text
from ruclogin import (
    LoginSession,
    SessionState,
    check_cookies_detailed,
    get_username_and_password,
    update_username_and_password,
)
from ruclogin.settings import load_settings as load_login_settings
from ruclogin.settings import write_settings as write_login_settings
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Input, Label, RichLog, Select, Static, Switch

from .. import theme
from ..paths import CoursePaths
from .dashboard import WidgetVoice

DOMAIN = "jw"
BROWSERS = [("Bundled Chromium", "chromium"), ("Chrome", "chrome"), ("Edge", "msedge")]


class SignInPane(Vertical):
    DEFAULT_CSS = """
    SignInPane { padding: 0 1; }
    SignInPane #state { height: auto; margin: 1 0; }
    SignInPane .row { height: auto; margin-bottom: 1; }
    SignInPane .row Label { width: 18; margin-top: 1; }
    SignInPane .row Label.note { width: 1fr; }
    SignInPane .row Input { width: 40; }
    SignInPane .row Select { width: 40; }
    SignInPane #log { height: 1fr; border-top: solid $panel; }
    """

    def __init__(self, paths: CoursePaths) -> None:
        super().__init__()
        self.paths = paths.login_paths
        self._job: asyncio.Task[None] | None = None
        self.state_text = Text("Session: not checked yet", style="dim")
        """The one line that says where the session stands, for a test to read."""

    def compose(self) -> ComposeResult:
        username, password = get_username_and_password(self.paths)
        browser = load_login_settings(self.paths).browser
        yield Static(self.state_text, id="state")
        with Horizontal(classes="row"):
            yield Label("Student number")
            yield Input(value=username, id="username")
        with Horizontal(classes="row"):
            yield Label("Password")
            yield Input(value=password, password=True, id="password")
        with Horizontal(classes="row"):
            yield Label("Remember")
            yield Switch(value=True, id="remember")
            yield Label(
                "in the system keyring; the config file if there is none",
                classes="note",
            )
        with Horizontal(classes="row"):
            yield Label("Browser")
            yield Select(BROWSERS, value=browser, allow_blank=False, id="browser")
        with Horizontal(classes="row"):
            yield Button("Sign in", id="signin", variant="primary")
            yield Button("Check session", id="check")
        yield RichLog(id="log", wrap=True, markup=False)

    def on_mount(self) -> None:
        self._job = asyncio.create_task(self._check())

    def _line(self, text: RenderableType) -> None:
        self.query_one("#log", RichLog).write(text)

    def _state(self, text: Text) -> None:
        self.state_text = text
        self.query_one("#state", Static).update(text)

    @on(Button.Pressed, "#check")
    def _on_check(self) -> None:
        if self._job is None or self._job.done():
            self._job = asyncio.create_task(self._check())

    @on(Button.Pressed, "#signin")
    def _on_sign_in(self) -> None:
        if self._job is None or self._job.done():
            self._job = asyncio.create_task(self._sign_in())

    async def _check(self) -> None:
        self._state(Text("Session: checking…", style=theme.STYLE_WAITING))
        session = LoginSession(paths=self.paths, voice=WidgetVoice(self._line))
        cookies = await session.saved_session(DOMAIN)
        if not cookies:
            self._state(Text("Session: none saved. Sign in below.", style="dim"))
            return
        check = await check_cookies_detailed(cookies, DOMAIN)
        if check.state is SessionState.VALID:
            self._state(
                Text.assemble(
                    (f"{theme.OK} Session valid", theme.STYLE_OK),
                    f" — {check.message}" if check.message else "",
                )
            )
        elif check.state is SessionState.EXPIRED:
            self._state(
                Text(
                    f"{theme.BLOCKED} Session expired. Sign in again.",
                    style=theme.STYLE_BLOCKED,
                )
            )
        else:
            self._state(
                Text(
                    f"{theme.WARNING} Could not reach the academic system to check.",
                    style=theme.STYLE_WARNING,
                )
            )

    async def _sign_in(self) -> None:
        button = self.query_one("#signin", Button)
        button.disabled = True
        username = self.query_one("#username", Input).value.strip()
        password = self.query_one("#password", Input).value
        select = cast("Select[str]", self.query_one("#browser", Select))
        browser = str(select.value)
        try:
            settings = load_login_settings(self.paths)
            if settings.browser != browser:
                settings.browser = browser
                write_login_settings(settings, self.paths)
            if self.query_one("#remember", Switch).value and username and password:
                update_username_and_password(
                    username, password, allow_plaintext_fallback=True, paths=self.paths
                )
            self._state(Text("Signing in…", style=theme.STYLE_WAITING))
            session = LoginSession(paths=self.paths, voice=WidgetVoice(self._line))
            cookies = await session.interactive_login(
                domain=DOMAIN, username=username, password=password
            )
            check = await check_cookies_detailed(cookies, DOMAIN)
            self._state(
                Text.assemble(
                    (f"{theme.OK} Signed in", theme.STYLE_OK),
                    f" — {check.message}" if check.message else "",
                )
            )
        except Exception as exc:
            self._state(Text(f"{theme.BLOCKED} {exc}", style=theme.STYLE_BLOCKED))
        finally:
            button.disabled = False
