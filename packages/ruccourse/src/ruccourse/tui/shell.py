"""What each typed command does. The grammar is the CLI's, so the README's
lines work verbatim in the app."""

from __future__ import annotations

import asyncio
import logging
import shlex
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from tempfile import TemporaryDirectory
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
from ..commands import parse_until
from ..course import renumber
from ..courses import load_courses, load_headers, save_courses
from ..paths import CoursePaths
from ..preflight import PreFlight, PreFlightReport
from ..present import (
    REORDER_NOTE,
    checklist,
    courses_table,
    paths_table,
    settings_table,
)
from ..runner import CourseRunner
from ..settings import CourseSettings, load_settings, write_settings
from ..simulation import FakeClock, demo_courses, plausible_system, run_simulation
from ..window import RoundWindow
from .dashboard import WidgetDashboard
from .transcript import Transcript
from .voices import ActionVoice, CaptureVoice, Line, LineVoice, LogLineHandler

DOMAIN = "jw"
RISK = (
    "Students have been penalised for using automated course selection "
    "tools. If you cannot assess that risk yourself, stop here."
)

Handler = Callable[["Shell", list[str]], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class Command:
    name: str
    usage: str
    summary: str
    handler: Handler


COMMANDS: list[Command] = []
"""In the order the menu lists them: the order they are defined below."""


def command(usage: str, summary: str) -> Callable[[Handler], Handler]:
    """Register a `Shell` method as a command; its first word is the name."""

    def register(handler: Handler) -> Handler:
        COMMANDS.append(Command(usage.split(maxsplit=1)[0], usage, summary, handler))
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
    ) -> None:
        self.paths = paths
        self.out = transcript
        self.questions = questions
        self.on_quit = on_quit
        self.on_status = on_status
        self.run_bar = run_bar
        """A bar of its own for the run's status line: the frame in the
        transcript scrolls away under the timeline; this never does."""
        self.job: asyncio.Task[None] | None = None

    @property
    def busy(self) -> bool:
        return self.job is not None and not self.job.done()

    def submit(self, line: str) -> None:
        line = line.strip().lstrip("/")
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
        elif self.busy:
            self._say(
                "Something is running; stop it first (Esc).", style=theme.STYLE_WARNING
            )
        else:
            self.job = asyncio.create_task(self._guarded(found.handler, args))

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
            self.on_status("")

    def _say(self, text: str, *, style: str = "") -> None:
        self.out.say(Text(text, style=style))

    async def ask(self, question: str, *, password: bool = False) -> str:
        """Ask in the transcript, answer at the prompt; the answer is echoed
        like a command, a password as dots."""
        self.out.say(Text.assemble(("? ", theme.ACCENT), (question, theme.STYLE_TITLE)))
        answer = await self.questions.ask(question, password=password)
        self.out.echo("•" * 8 if password and answer else answer)
        return answer

    async def session_state(self) -> str:
        """For the hint line: whether there is a session and whether it works."""
        session = LoginSession(paths=self.paths.login_paths)
        cookies = await session.saved_session(DOMAIN)
        if not cookies:
            return "no session"
        result = await check_cookies_detailed(cookies, DOMAIN)
        if result.state is SessionState.VALID:
            return "session ok"
        if result.state is SessionState.EXPIRED:
            return "session expired"
        return "session unchecked"

    # -- the commands, in menu order ------------------------------------------

    @command("doctor", "Check the setup offline")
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

    @command("collect", "Capture courses in a browser; close it when done")
    async def collect(self, _args: list[str]) -> None:
        action = self.out.action(
            "Opening a browser; click each course once, then close the window"
        )
        try:
            captured = await collect_courses_async(
                paths=self.paths, voice=CaptureVoice(action)
            )
        except Exception:
            action.finish("Nothing captured", ok=False)
            raise
        action.finish(f"Captured {len(captured)} course(s)")
        await self.courses([])

    @command("courses [move A B | remove N]", "The course list, in order")
    async def courses(self, args: list[str]) -> None:
        entries = load_courses(self.paths)
        match args:
            case []:
                pass
            case ["move", frm, to]:
                a, b = _position(frm, entries), _position(to, entries)
                entries.insert(b - 1, entries.pop(a - 1))
                save_courses(self.paths, renumber(entries))
            case ["remove", at]:
                dropped = entries.pop(_position(at, entries) - 1)
                save_courses(self.paths, renumber(entries))
                self._say(f"Removed {dropped.name}.", style=theme.STYLE_DIM)
            case _:
                msg = "Usage: courses [move FROM TO | remove N]"
                raise ValueError(msg)
        entries = load_courses(self.paths)
        if not entries:
            self._say("No courses captured yet. Run collect.", style=theme.STYLE_DIM)
            return
        self.out.say(
            courses_table([(c.row, c.name, c.semester_label) for c in entries])
        )
        self.out.say(REORDER_NOTE)

    @command("simulate [--until HH:MM]", "Rehearse a night in seconds")
    async def simulate(self, args: list[str]) -> None:
        until = _until(args)
        settings = load_settings(self.paths)
        captured = load_courses(self.paths)
        courses = captured or demo_courses()
        clock = FakeClock(datetime.now().replace(microsecond=0))
        for_seconds = (
            (until - clock.now()).total_seconds()
            if until is not None
            else 3 * settings.round_interval_minutes * 60
        )
        which = "your captured courses" if captured else "a demonstration list"
        self._say(
            f"Rehearsing {for_seconds / 60:.0f} minutes against a fake academic "
            f"system with {which}. Nothing reaches the university.",
            style=theme.STYLE_DIM,
        )
        dashboard, line = self._screen(clock)
        self.on_status("rehearsing")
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
                voice=LineVoice(line),
            )

    @command("run [--burst] [--until HH:MM] [--yes]", "Sign in, capture, run")
    async def run(self, args: list[str]) -> None:
        """The whole evening from one word: whatever is missing is done first."""
        until = _until(args)
        if await self.session_state() != "session ok":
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
                deadline=until,
                voice=LineVoice(line),
            )
            await runner.run(burst="--burst" in args)
        finally:
            logging.getLogger().removeHandler(handler)

    @command("config [key [value]]", "Show or change a setting")
    async def config(self, args: list[str]) -> None:
        data = load_settings(self.paths).model_dump()
        match args:
            case []:
                self.out.say(settings_table(data))
            case [key] if key in data:
                self._say(f"{key} = {data[key]}")
            case [key, value] if key in data:
                data[key] = _coerce(value, like=data[key])
                write_settings(CourseSettings(**data), self.paths)
                self._say(f"{key} = {data[key]}", style=theme.STYLE_OK)
            case [key, *_]:
                msg = f"Unknown config key: {key}"
                raise ValueError(msg)
            case _:
                msg = "Usage: config [key [value]]"
                raise ValueError(msg)

    @command("paths", "Where everything lives")
    async def show_paths(self, _args: list[str]) -> None:
        self.out.say(paths_table(self.paths))

    @command("stop", "Stop what is running (or press Esc)")
    async def _stop(self, _args: list[str]) -> None:
        """Dispatched by `submit` itself, since it must work while busy."""

    @command("clear", "Clear the transcript")
    async def clear(self, _args: list[str]) -> None:
        await self.out.remove_children()

    @command("help", "This list")
    async def help(self, _args: list[str]) -> None:
        table = theme.table("Command", "What it does")
        for entry in COMMANDS:
            table.add_row(Text(entry.usage, style=theme.STYLE_TITLE), entry.summary)
        self.out.say(table)

    @command("quit", "Leave (or ctrl+c)")
    async def quit(self, _args: list[str]) -> None:
        self.on_quit()

    # -- shared pieces ----------------------------------------------------------

    def _report(self, report: PreFlightReport, settings: CourseSettings) -> None:
        self.out.say(theme.frame(checklist(report), "Pre-flight"))
        if report.sound:
            rhythm = RoundWindow(settings, ServerClock()).schedule()
            self.out.say(
                Text.assemble(
                    (f"{theme.OK} Ready to run.", theme.STYLE_OK),
                    (f"  Rounds: {rhythm}.", theme.STYLE_DIM),
                )
            )
            return
        blockers = len(report.blockers)
        self._say(
            f"{theme.BLOCKED} Not ready. {blockers} blocker"
            f"{'s' if blockers != 1 else ''} would waste the whole night.",
            style=theme.STYLE_BLOCKED,
        )

    def _screen(self, clock: Clock) -> tuple[WidgetDashboard, Line]:
        """A run's place in the transcript: a frame that stays last, and the
        lines it leaves behind slipping in above it."""
        frame = self.out.say("")

        def line(renderable: RenderableType) -> None:
            self.out.say(renderable, above=frame)

        dashboard = WidgetDashboard(
            clock=clock, frame=frame.update, line=line, bar=self.run_bar
        )
        return dashboard, line


def _until(args: list[str]) -> datetime | None:
    if "--until" not in args:
        return None
    index = args.index("--until")
    if index + 1 >= len(args):
        msg = "--until needs a time: HH:MM or YYYY-MM-DD HH:MM"
        raise ValueError(msg)
    return parse_until(args[index + 1])


def _position(word: str, entries: Sequence[object]) -> int:
    """A 1-based position from `courses`, or a plain error."""
    try:
        index = int(word)
    except ValueError:
        msg = f"Not a position: {word!r}"
        raise ValueError(msg) from None
    if not 1 <= index <= len(entries):
        msg = f"No course at position {index}."
        raise ValueError(msg)
    return index


def _coerce(value: str, *, like: object) -> object:
    """Read a typed value the way `config set` does."""
    if isinstance(like, bool):
        return value.lower() in {"1", "true", "yes", "y", "on"}
    if isinstance(like, int):
        return int(value)
    if isinstance(like, float):
        return float(value)
    return value
