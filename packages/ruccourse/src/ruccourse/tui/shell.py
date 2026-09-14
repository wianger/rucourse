"""What each typed command does. The grammar is the CLI's, so the README's
lines work verbatim in the app."""

from __future__ import annotations

import asyncio
import logging
import shlex
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from rich.console import RenderableType
from rich.text import Text
from ruclogin import (
    LoginSession,
    SessionState,
    check_cookies_detailed,
    get_username_and_password,
    update_username_and_password,
)

from .. import theme
from ..clock import Clock, ServerClock, SystemClock
from ..collector import collect_courses_async
from ..commands import check_order, parse_from, parse_until
from ..courses import load_courses, move_course, remove_course
from ..paths import CoursePaths
from ..preflight import PreFlight, PreFlightReport
from ..present import (
    REORDER_NOTE,
    RISK,
    checklist,
    courses_table,
    paths_table,
    settings_table,
    tuning_report,
    verdict,
)
from ..record import last_run
from ..runner import CourseRunner
from ..settings import CourseSettings, load_settings, set_setting
from ..simulation import Rehearsal
from ..tuning import advise, gather
from ..view import RunView
from ..window import RoundWindow
from .dashboard import WidgetDashboard
from .transcript import Transcript
from .voices import ActionVoice, CaptureVoice, Line, LineVoice, LogLineHandler

DOMAIN = "jw"

Handler = Callable[["Shell", list[str]], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class Command:
    name: str
    usage: str
    summary: str
    handler: Handler
    quick: bool
    """Over in a moment and nothing to do with a run: allowed while one is on."""


@dataclass(frozen=True, slots=True)
class Choice:
    """One thing the word being typed could be."""

    text: str
    """What goes in the line."""
    label: str
    hint: str


COMMANDS: list[Command] = []
"""In the order the menu lists them: the order they are defined below."""


def command(
    usage: str, summary: str, *, quick: bool = False
) -> Callable[[Handler], Handler]:
    """Register a `Shell` method as a command; its first word is the name."""

    def register(handler: Handler) -> Handler:
        name = usage.split(maxsplit=1)[0]
        COMMANDS.append(Command(name, usage, summary, handler, quick))
        return handler

    return register


class Questions(Protocol):
    """Where the shell's questions go: asked on screen, answered at the prompt."""

    def ask(self, question: str, *, password: bool = False) -> Awaitable[str]: ...


class Shell:
    """Runs commands against the transcript. One job at a time."""

    def __init__(
        self,
        paths: CoursePaths,
        transcript: Transcript,
        *,
        questions: Questions,
        on_quit: Callable[[], None],
        on_status: Callable[[str], None],
        run_bar: Line,
        on_view: Callable[[RunView], None] | None = None,
    ) -> None:
        self.paths = paths
        self.out = transcript
        self.questions = questions
        self.on_quit = on_quit
        self.on_status = on_status
        self.run_bar = run_bar
        self.on_view = on_view
        """A bar of its own for the run's status line: the frame in the
        transcript scrolls away under the timeline; this never does."""
        self.job: asyncio.Task[None] | None = None
        self._asides: list[asyncio.Task[None]] = []
        """Quick commands in flight, held so the loop does not drop them."""

    @property
    def busy(self) -> bool:
        return self.job is not None and not self.job.done()

    def submit(self, line: str) -> None:
        line = line.strip().lstrip("/")
        if line == "?":
            line = "help"
        if not line:
            return
        self.out.echo(line)
        try:
            name, *args = shlex.split(line)
        except ValueError as exc:
            self._say(str(exc), style=theme.STYLE_BLOCKED)
            return
        found = next((c for c in COMMANDS if c.name == name), None)
        if found is None:
            self._say(
                f"Unknown command {name!r}. Type / to see them.",
                style=theme.STYLE_WARNING,
            )
        elif found.name == "stop":
            self.stop()
        elif found.quick:
            # Reading the list or the settings while a run is on is fine; it
            # is a second run, or a browser, that would collide.
            aside = asyncio.create_task(self._guarded(found.handler, args))
            self._asides.append(aside)
        elif self.busy:
            self._say(
                "Something is running; stop it first (Esc).", style=theme.STYLE_WARNING
            )
        else:
            self.job = asyncio.create_task(self._guarded(found.handler, args))

    def complete(self, line: str) -> list[Choice]:
        """What the word being typed could be: a command, or an argument
        the command takes. The prompt shows these under `/`."""
        words = line.lstrip("/").split(" ")
        partial = words[-1]
        if len(words) == 1:
            return [
                Choice(c.name, f"/{c.usage}", c.summary)
                for c in COMMANDS
                if c.name.startswith(partial)
            ]
        name, given = words[0], words[1:-1]
        match name, given:
            case "config", []:
                fields = CourseSettings.model_fields
                data = load_settings(self.paths).model_dump()
                choices = [Choice(k, k, str(data[k])) for k in fields]
            case "courses", []:
                choices = [
                    Choice("move", "move", "A B"),
                    Choice("remove", "remove", "N"),
                ]
            case "courses", [_, *_]:
                choices = [
                    Choice(str(c.row), str(c.row), c.name)
                    for c in load_courses(self.paths)
                ]
            case (("run" | "simulate"), _):
                flags = {
                    "--from": "HH:MM",
                    "--until": "HH:MM",
                    "--burst": "",
                    "--yes": "",
                }
                if name == "simulate":
                    flags = {"--from": "HH:MM", "--until": "HH:MM"}
                choices = [Choice(f, f, h) for f, h in flags.items() if f not in given]
            case _:
                choices = []
        return [c for c in choices if c.text.startswith(partial)]

    def stop(self) -> None:
        if self.busy:
            assert self.job is not None
            self.job.cancel()

    async def _guarded(self, handler: Handler, args: list[str]) -> None:
        try:
            await handler(self, args)
        except asyncio.CancelledError:
            self._say("Stopped.", style=theme.STYLE_DIM)
        except BaseExceptionGroup as group:
            # A failure inside the run's TaskGroup arrives wrapped.
            for exc in group.exceptions:
                self._say(str(exc), style=theme.STYLE_BLOCKED)
        except Exception as exc:
            self._say(str(exc), style=theme.STYLE_BLOCKED)
        finally:
            self._asides = [task for task in self._asides if not task.done()]
            if not self.busy:
                self.on_status("")

    def _say(self, text: str, *, style: str = "") -> None:
        self.out.say(Text(text, style=style))

    async def ask(self, question: str, *, password: bool = False) -> str:
        """Ask in the transcript, answer at the prompt; the answer is echoed
        like a command, a password as dots."""
        self.out.say(Text.assemble(("? ", theme.ACCENT), (question, theme.STYLE_NAME)))
        answer = await self.questions.ask(question, password=password)
        self.out.echo("•" * 8 if password and answer else answer)
        return answer

    def opening(self) -> None:
        """What the app says first: how the last run went, if there was one."""
        last = last_run(self.paths.runs_dir)
        if last is not None:
            self._say(last.describe(), style=theme.STYLE_DIM)

    async def session_state(self) -> SessionState | None:
        """Whether there is a session and whether it works; None when there
        is none saved at all."""
        session = LoginSession(paths=self.paths.login_paths)
        cookies = await session.saved_session(DOMAIN)
        if not cookies:
            return None
        return (await check_cookies_detailed(cookies, DOMAIN)).state

    # -- the commands, in menu order ------------------------------------------

    @command("doctor", "Check the setup offline", quick=True)
    async def doctor(self, _args: list[str]) -> None:
        settings = load_settings(self.paths)
        self._report(PreFlight(paths=self.paths, settings=settings).offline(), settings)

    @command("check", "Ask the academic system whether the session works")
    async def check(self, _args: list[str]) -> None:
        action = self.out.action("Asking the academic system")
        settings = load_settings(self.paths)
        report = await PreFlight(paths=self.paths, settings=settings).online()
        action.finish("Checked with the server")
        self._report(report, settings)

    @command("login", "Sign in and save the session")
    async def login(self, _args: list[str]) -> None:
        login_paths = self.paths.login_paths
        username, password = get_username_and_password(login_paths)
        if not username:
            username = (await self.ask("Student number")).strip()
        if username and not password:
            password = await self.ask("Password", password=True)
        if username and password:
            await self._remember(username, password)
        action = self.out.action("Signing in")
        session = LoginSession(paths=login_paths, voice=ActionVoice(action))
        try:
            cookies = await session.interactive_login(
                domain=DOMAIN, username=username, password=password
            )
        except (RuntimeError, TimeoutError, OSError):
            action.finish("Sign-in failed", ok=False)
            raise
        check = await check_cookies_detailed(cookies, DOMAIN)
        action.finish(f"Signed in{f' — {check.message}' if check.message else ''}")

    async def _remember(self, username: str, password: str) -> None:
        """Store the credentials: the keyring, or the config file if asked."""
        login_paths = self.paths.login_paths
        try:
            update_username_and_password(username, password, paths=login_paths)
        except RuntimeError:
            keep = await self.ask(
                "No system keyring. Store the password in the config file, "
                "readable only by you? (y/N)"
            )
            if keep.lower().startswith("y"):
                update_username_and_password(
                    username, password, allow_plaintext_fallback=True, paths=login_paths
                )

    @command("collect [--replace]", "Capture courses in a browser; close it when done")
    async def collect(self, args: list[str]) -> None:
        action = self.out.action(
            "Opening a browser; click each course once, then close the window"
        )
        try:
            saved = await collect_courses_async(
                paths=self.paths,
                replace="--replace" in args,
                voice=CaptureVoice(action),
            )
        except Exception:
            action.finish("Nothing captured", ok=False)
            raise
        action.finish(f"{len(saved)} course(s) on the list")
        await self.courses([])

    @command("courses [move A B | remove N]", "The course list, in order", quick=True)
    async def courses(self, args: list[str]) -> None:
        match args:
            case []:
                pass
            case ["move", frm, to]:
                moved = move_course(self.paths, _number(frm), _number(to))
                self._say(
                    f"Moved {moved.name} to position {to}.", style=theme.STYLE_DIM
                )
            case ["remove", at]:
                dropped = remove_course(self.paths, _number(at))
                self._say(f"Removed {dropped.name}.", style=theme.STYLE_DIM)
            case _:
                msg = "Usage: courses [move FROM TO | remove N]"
                raise ValueError(msg)
        entries = load_courses(self.paths)
        if not entries:
            self._say("No courses captured yet. Run collect.", style=theme.STYLE_DIM)
            return
        rows = [(c.row, c.name, c.semester_label) for c in entries]
        self.out.say(courses_table(rows))
        self.out.say(REORDER_NOTE)

    @command("simulate [--from HH:MM] [--until HH:MM]", "Rehearse a night in seconds")
    async def simulate(self, args: list[str]) -> None:
        settings = load_settings(self.paths)
        until, start = _until(args), _from(args)
        check_order(start, until)
        rehearsal = Rehearsal.plan(self.paths, settings, until=until, start=start)
        self._say(rehearsal.describe, style=theme.STYLE_DIM)
        dashboard, line = self._screen(rehearsal.clock)
        self.on_status("rehearsing")
        await rehearsal.run(settings, dashboard=dashboard, voice=LineVoice(line))

    @command(
        "run [--burst] [--from HH:MM] [--until HH:MM] [--yes]", "Sign in, capture, run"
    )
    async def run(self, args: list[str]) -> None:
        """The whole evening from one word: whatever is missing is done first."""
        until, start = _until(args), _from(args)
        check_order(start, until)
        if "--burst" in args and start is not None:
            msg = "--burst sends at startup; --from says not to. Pick one."
            raise ValueError(msg)
        state = await self.session_state()
        # Not on UNREACHABLE: the session was never given a chance to prove
        # itself, and a browser opened on a network that is down is a second
        # failure in place of the one the pre-flight is about to explain.
        if state in (None, SessionState.EXPIRED):
            self._say("No working session, so first:", style=theme.STYLE_DIM)
            await self.login([])
        if not load_courses(self.paths):
            self._say("No courses captured, so next:", style=theme.STYLE_DIM)
            await self.collect([])
        settings = load_settings(self.paths)
        action = self.out.action("Pre-flight")
        report = await PreFlight(paths=self.paths, settings=settings).online()
        if not report.sound:
            action.finish("Not ready", ok=False)
            self._report(report, settings)
            return
        action.finish("Pre-flight passed")
        if not {"--yes", "-y"} & set(args):
            self._say(RISK, style=f"bold {theme.STYLE_WARNING}")
            answer = await self.ask("I understand the risk. Continue? (Y/n)")
            if answer.strip().lower().startswith("n"):
                self._say("Not started.", style=theme.STYLE_DIM)
                return
        dashboard, line = self._screen(SystemClock())
        handler = LogLineHandler(line)
        logging.getLogger().addHandler(handler)
        self.on_status("running")
        try:
            runner = CourseRunner.create(
                paths=self.paths,
                dashboard=dashboard,
                stop_time=until,
                start_time=start,
                voice=LineVoice(line),
            )
            await runner.run(burst="--burst" in args)
        finally:
            logging.getLogger().removeHandler(handler)

    @command("config [key [value]]", "Show or change a setting", quick=True)
    async def config(self, args: list[str]) -> None:
        data = load_settings(self.paths).model_dump()
        match args:
            case []:
                self.out.say(settings_table(data))
            case [key] if key in data:
                self._say(f"{key} = {data[key]}")
            case [key, value]:
                stored = set_setting(self.paths, key, value)
                self._say(f"{key} = {stored}", style=theme.STYLE_OK)
            case [key, *_]:
                msg = f"Unknown config key: {key}"
                raise ValueError(msg)
            case _:
                msg = "Usage: config [key [value]]"
                raise ValueError(msg)

    @command("tune", "What the Round records say about the aim", quick=True)
    async def tune(self, _args: list[str]) -> None:
        evidence = gather(self.paths.runs_dir, self.paths.rehearsals_dir)
        advice = advise(evidence, load_settings(self.paths))
        self.out.say(tuning_report(evidence, advice))

    @command("paths", "Where everything lives", quick=True)
    async def show_paths(self, _args: list[str]) -> None:
        self.out.say(paths_table(self.paths))

    @command("stop", "Stop what is running (or press Esc)")
    async def _stop(self, _args: list[str]) -> None:
        """Dispatched by `submit` itself, since it must work while busy."""

    @command("clear", "Clear the transcript", quick=True)
    async def clear(self, _args: list[str]) -> None:
        await self.out.remove_children()

    @command("help", "This list", quick=True)
    async def help(self, _args: list[str]) -> None:
        table = theme.table("Command", "What it does")
        for entry in COMMANDS:
            table.add_row(Text(entry.usage, style=theme.STYLE_NAME), entry.summary)
        self.out.say(table)

    @command("quit", "Leave (or ctrl+c)", quick=True)
    async def quit(self, _args: list[str]) -> None:
        self.on_quit()

    # -- shared pieces ----------------------------------------------------------

    def _report(self, report: PreFlightReport, settings: CourseSettings) -> None:
        self.out.say(theme.frame(checklist(report), "Pre-flight"))
        line = verdict(report)
        if report.sound:
            rhythm = RoundWindow(settings, ServerClock()).schedule()
            line.append(f"  Rounds: {rhythm}.", style=theme.STYLE_DIM)
        self.out.say(line)

    def _screen(self, clock: Clock) -> tuple[WidgetDashboard, Line]:
        """A run's place in the transcript: a frame that stays last, and the
        lines it leaves behind slipping in above it."""
        frame = self.out.say("")

        def line(renderable: RenderableType) -> None:
            self.out.say(renderable, above=frame)

        dashboard = WidgetDashboard(
            clock=clock,
            frame=frame.update,
            line=line,
            bar=self.run_bar,
            watch=self.on_view,
        )
        return dashboard, line


def _until(args: list[str]) -> datetime | None:
    return parse_until(_flag_value(args, "--until"))


def _from(args: list[str]) -> datetime | None:
    return parse_from(_flag_value(args, "--from"))


def _flag_value(args: list[str], flag: str) -> str | None:
    if flag not in args:
        return None
    index = args.index(flag)
    if index + 1 >= len(args):
        msg = f"{flag} needs a time: HH:MM or YYYY-MM-DD HH:MM"
        raise ValueError(msg)
    return args[index + 1]


def _number(word: str) -> int:
    try:
        return int(word)
    except ValueError:
        msg = f"Not a position: {word!r}"
        raise ValueError(msg) from None
