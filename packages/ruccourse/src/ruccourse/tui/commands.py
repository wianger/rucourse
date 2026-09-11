"""What each typed command does. The grammar is the CLI's, so the README's
lines work verbatim in the app."""

from __future__ import annotations

import asyncio
import logging
import shlex
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from tempfile import TemporaryDirectory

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

from .. import theme
from ..clock import ServerClock, SystemClock
from ..collector import collect_courses_async
from ..commands import parse_until
from ..course import renumber
from ..courses import load_courses, load_headers, save_courses
from ..paths import CoursePaths
from ..preflight import PreFlight
from ..present import checklist, courses_table, paths_table, settings_table
from ..runner import CourseRunner
from ..settings import CourseSettings, load_settings, write_settings
from ..simulation import FakeClock, demo_courses, plausible_system, run_simulation
from ..window import RoundWindow
from .dashboard import LogLineHandler, WidgetDashboard, WidgetVoice
from .transcript import ActionBlock, Block, Transcript

DOMAIN = "jw"
RISK = (
    "Students have been penalised for using automated course selection "
    "tools. If you cannot assess that risk yourself, stop here."
)


@dataclass(frozen=True, slots=True)
class Command:
    name: str
    usage: str
    summary: str


COMMANDS = [
    Command("doctor", "doctor", "Check the setup offline"),
    Command("check", "check", "Ask the academic system whether the session works"),
    Command("login", "login", "Sign in and save the session"),
    Command("collect", "collect", "Capture courses in a browser; close it when done"),
    Command("courses", "courses [move A B | remove N]", "The course list, in order"),
    Command("simulate", "simulate [--until HH:MM]", "Rehearse a night in seconds"),
    Command("run", "run [--burst] [--until HH:MM]", "The real thing"),
    Command("stop", "stop", "Stop what is running (or press Esc)"),
    Command("config", "config [key [value]]", "Show or change a setting"),
    Command("paths", "paths", "Where everything lives"),
    Command("clear", "clear", "Clear the transcript"),
    Command("help", "help", "This list"),
    Command("quit", "quit", "Leave (or ctrl+c)"),
]


class Asker:
    """Questions asked in the transcript, one at a time, answered at the prompt."""

    def __init__(self) -> None:
        self.pending: asyncio.Future[str] | None = None
        self.password = False
        self.question = ""

    def ask(self, question: str, *, password: bool = False) -> asyncio.Future[str]:
        self.pending = asyncio.get_running_loop().create_future()
        self.question = question
        self.password = password
        return self.pending

    def answer(self, text: str) -> bool:
        if self.pending is None or self.pending.done():
            return False
        self.pending.set_result(text)
        self.pending = None
        return True

    @property
    def waiting(self) -> bool:
        return self.pending is not None and not self.pending.done()


class Shell:
    """Runs commands against the transcript. One job at a time."""

    def __init__(
        self,
        paths: CoursePaths,
        transcript: Transcript,
        *,
        asker: Asker,
        on_quit: Callable[[], None],
        on_status: Callable[[str], None],
    ) -> None:
        self.paths = paths
        self.out = transcript
        self.asker = asker
        self.on_quit = on_quit
        self.on_status = on_status
        self.job: asyncio.Task[None] | None = None

    @property
    def busy(self) -> bool:
        return self.job is not None and not self.job.done()

    def submit(self, line: str) -> None:
        """A line from the prompt: an answer if one is awaited, else a command."""
        if self.asker.waiting:
            self.out.echo("•" * 8 if self.asker.password else line)
            self.asker.answer(line)
            return
        line = line.strip().lstrip("/")
        if not line:
            return
        self.out.echo(line)
        try:
            words = shlex.split(line)
        except ValueError as exc:
            self.out.say(Text(str(exc), style=theme.STYLE_BLOCKED))
            return
        name, args = words[0], words[1:]
        if name == "stop":
            self.stop()
            return
        if self.busy:
            self.out.say(
                Text(
                    "Something is running; stop it first (Esc).",
                    style=theme.STYLE_WARNING,
                )
            )
            return
        handler = self._handlers().get(name)
        if handler is None:
            self.out.say(
                Text(
                    f"Unknown command {name!r}. Type / to see them.",
                    style=theme.STYLE_WARNING,
                )
            )
            return
        self.job = asyncio.create_task(self._guarded(handler, args))

    def stop(self) -> None:
        if self.busy:
            assert self.job is not None
            self.job.cancel()
        elif self.asker.waiting:
            self.asker.answer("")

    async def _guarded(self, handler: Handler, args: list[str]) -> None:
        try:
            await handler(args)
        except asyncio.CancelledError:
            self.out.say(Text("Stopped.", style=theme.STYLE_DIM))
        except BaseExceptionGroup as group:
            for exc in group.exceptions:
                self.out.say(Text(str(exc), style=theme.STYLE_BLOCKED))
        except Exception as exc:
            self.out.say(Text(str(exc), style=theme.STYLE_BLOCKED))
        finally:
            self.on_status("")

    def _handlers(self) -> dict[str, Handler]:
        return {
            "doctor": self.doctor,
            "check": self.check,
            "login": self.login,
            "collect": self.collect,
            "courses": self.courses,
            "simulate": self.simulate,
            "run": self.run,
            "config": self.config,
            "paths": self.show_paths,
            "clear": self.clear,
            "help": self.help,
            "quit": self.quit,
            "exit": self.quit,
        }

    # -- the commands ---------------------------------------------------------

    async def help(self, _args: list[str]) -> None:
        table = theme.table("Command", "What it does")
        for command in COMMANDS:
            table.add_row(Text(command.usage, style=theme.STYLE_TITLE), command.summary)
        self.out.say(table)

    async def quit(self, _args: list[str]) -> None:
        self.on_quit()

    async def clear(self, _args: list[str]) -> None:
        await self.out.remove_children()

    async def show_paths(self, _args: list[str]) -> None:
        self.out.say(paths_table(self.paths))

    async def doctor(self, _args: list[str]) -> None:
        settings = load_settings(self.paths)
        report = PreFlight(paths=self.paths, settings=settings).offline()
        self._report(report, settings)

    async def check(self, _args: list[str]) -> None:
        action = self.out.action("Asking the academic system")
        settings = load_settings(self.paths)
        report = await PreFlight(paths=self.paths, settings=settings).online()
        action.finish("Checked with the server")
        self._report(report, settings)

    def _report(self, report: object, settings: CourseSettings) -> None:
        from ..preflight import PreFlightReport

        assert isinstance(report, PreFlightReport)
        self.out.say(theme.frame(checklist(report), "Pre-flight"))
        if report.sound:
            rhythm = RoundWindow(settings, ServerClock()).schedule()
            self.out.say(
                Text.assemble(
                    (f"{theme.OK} Ready to run.", theme.STYLE_OK),
                    (f"  Rounds: {rhythm}.", theme.STYLE_DIM),
                )
            )
        else:
            blockers = len(report.blockers)
            self.out.say(
                Text(
                    f"{theme.BLOCKED} Not ready. {blockers} blocker"
                    f"{'s' if blockers != 1 else ''} would waste the whole night.",
                    style=theme.STYLE_BLOCKED,
                )
            )

    async def login(self, _args: list[str]) -> None:
        login_paths = self.paths.login_paths
        username, password = get_username_and_password(login_paths)
        if not username:
            username = (await self.asker.ask("Student number")).strip()
        if username and not password:
            password = await self.asker.ask("Password", password=True)
            if password:
                try:
                    update_username_and_password(
                        username,
                        password,
                        allow_plaintext_fallback=False,
                        paths=login_paths,
                    )
                except RuntimeError:
                    keep = await self.asker.ask(
                        "No system keyring. Store the password in the config file, "
                        "readable only by you? (y/N)"
                    )
                    if keep.lower().startswith("y"):
                        update_username_and_password(
                            username,
                            password,
                            allow_plaintext_fallback=True,
                            paths=login_paths,
                        )
        action = self.out.action("Signing in")
        session = LoginSession(paths=login_paths, voice=ActionVoice(action))
        try:
            cookies = await session.interactive_login(
                domain=DOMAIN, username=username, password=password
            )
        except (RuntimeError, TimeoutError, OSError) as exc:
            action.finish(f"Sign-in failed: {exc}", ok=False)
            return
        check = await check_cookies_detailed(cookies, DOMAIN)
        who = f" — {check.message}" if check.message else ""
        action.finish(f"Signed in{who}")

    async def collect(self, _args: list[str]) -> None:
        action = self.out.action(
            "Opening a browser; click each course once, then close the window"
        )
        voice = CaptureVoice(action)
        try:
            captured = await collect_courses_async(paths=self.paths, voice=voice)
        except Exception as exc:
            action.finish(f"Nothing captured: {exc}", ok=False)
            return
        action.finish(f"Captured {len(captured)} course(s)")
        await self.courses([])

    async def courses(self, args: list[str]) -> None:
        entries = load_courses(self.paths)
        if args[:1] == ["move"] and len(args) == 3:
            frm, to = int(args[1]), int(args[2])
            for index in (frm, to):
                if not 1 <= index <= len(entries):
                    msg = f"No course at position {index}."
                    raise ValueError(msg)
            entries.insert(to - 1, entries.pop(frm - 1))
            save_courses(self.paths, renumber(entries))
            entries = load_courses(self.paths)
        elif args[:1] == ["remove"] and len(args) == 2:
            index = int(args[1])
            if not 1 <= index <= len(entries):
                msg = f"No course at position {index}."
                raise ValueError(msg)
            dropped = entries.pop(index - 1)
            save_courses(self.paths, renumber(entries))
            self.out.say(Text(f"Removed {dropped.name}.", style=theme.STYLE_DIM))
            entries = load_courses(self.paths)
        elif args:
            msg = "Usage: courses [move FROM TO | remove N]"
            raise ValueError(msg)
        if not entries:
            self.out.say(
                Text("No courses captured yet. Run collect.", style=theme.STYLE_DIM)
            )
            return
        self.out.say(
            courses_table([(c.row, c.name, c.semester_label) for c in entries])
        )

    async def config(self, args: list[str]) -> None:
        settings = load_settings(self.paths)
        data = settings.model_dump()
        if not args:
            self.out.say(settings_table(data))
            return
        key = args[0]
        if key not in data:
            msg = f"Unknown config key: {key}"
            raise ValueError(msg)
        if len(args) == 1:
            self.out.say(Text(f"{key} = {data[key]}"))
            return
        value = args[1]
        current = data[key]
        if isinstance(current, bool):
            data[key] = value.lower() in {"1", "true", "yes", "y", "on"}
        elif isinstance(current, int):
            data[key] = int(value)
        elif isinstance(current, float):
            data[key] = float(value)
        else:
            data[key] = value
        write_settings(CourseSettings(**data), self.paths)
        self.out.say(Text(f"{key} = {data[key]}", style=theme.STYLE_OK))

    async def simulate(self, args: list[str]) -> None:
        until = _until(args)
        settings = load_settings(self.paths)
        captured = bool(load_courses(self.paths))
        courses = load_courses(self.paths) or demo_courses()
        clock = FakeClock(datetime.now().replace(microsecond=0))
        for_seconds = (
            (until - clock.now()).total_seconds()
            if until is not None
            else 3 * settings.round_interval_minutes * 60
        )
        which = "your captured courses" if captured else "a demonstration list"
        self.out.say(
            Text(
                f"Rehearsing {for_seconds / 60:.0f} minutes against a fake academic "
                f"system with {which}. Nothing reaches the university.",
                style=theme.STYLE_DIM,
            )
        )
        frame = self.out.say("")
        dashboard = WidgetDashboard(
            clock=clock, frame=frame.update, line=self._above(frame)
        )
        self.on_status("rehearsing · Esc to stop")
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
                voice=WidgetVoice(self._above(frame)),
            )

    async def run(self, args: list[str]) -> None:
        until = _until(args)
        burst = "--burst" in args
        settings = load_settings(self.paths)
        action = self.out.action("Pre-flight")
        report = await PreFlight(paths=self.paths, settings=settings).online()
        if not report.sound:
            action.finish("Not ready", ok=False)
            self._report(report, settings)
            return
        action.finish("Pre-flight passed")
        if "--yes" not in args and "-y" not in args:
            self.out.say(Text(RISK, style=f"bold {theme.STYLE_WARNING}"))
            answer = await self.asker.ask("I understand the risk. Continue? (Y/n)")
            if answer.strip().lower().startswith("n"):
                self.out.say(Text("Not started.", style=theme.STYLE_DIM))
                return
        frame = self.out.say("")
        line = self._above(frame)
        dashboard = WidgetDashboard(clock=SystemClock(), frame=frame.update, line=line)
        handler = LogLineHandler(line)
        logging.getLogger().addHandler(handler)
        self.on_status("running · Esc to stop")
        try:
            runner = CourseRunner.create(
                paths=self.paths,
                dashboard=dashboard,
                deadline=until,
                voice=WidgetVoice(line),
            )
            await runner.run(burst=burst)
        finally:
            logging.getLogger().removeHandler(handler)

    def _above(self, frame: Block) -> Callable[[RenderableType], None]:
        """Lines a run leaves behind go above its frame, which stays last."""

        def line(renderable: RenderableType) -> None:
            self.out.add(renderable, before=frame)

        return line


Handler = Callable[[list[str]], Awaitable[None]]


def _until(args: list[str]) -> datetime | None:
    if "--until" not in args:
        return None
    index = args.index("--until")
    if index + 1 >= len(args):
        msg = "--until needs a time: HH:MM or YYYY-MM-DD HH:MM"
        raise ValueError(msg)
    return parse_until(args[index + 1])


class ActionVoice:
    """A sign-in's voice: everything it says goes under the `⎿`."""

    def __init__(self, action: ActionBlock) -> None:
        self.action = action

    def say(self, text: str) -> None:
        self.action.note(Text.from_markup(text))

    def status(self, text: str) -> ActionVoice:
        self.say(text)
        return self

    def update(self, status: str) -> None:
        self.say(status)

    def __enter__(self) -> ActionVoice:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class CaptureVoice(ActionVoice):
    def captured(self, name: str, *, again: bool) -> None:
        if again:
            self.say(f"already captured {name}")
        else:
            self.say(f"[green]captured[/green] {name}")


def session_state_line(paths: CoursePaths) -> Awaitable[str]:
    """For the status bar: whether there is a session and whether it works."""

    async def check() -> str:
        session = LoginSession(paths=paths.login_paths)
        cookies = await session.saved_session(DOMAIN)
        if not cookies:
            return "no session"
        result = await check_cookies_detailed(cookies, DOMAIN)
        if result.state is SessionState.VALID:
            return "session ok"
        if result.state is SessionState.EXPIRED:
            return "session expired"
        return "session unchecked"

    return check()


__all__ = ["COMMANDS", "Asker", "Shell", "load_login_settings", "session_state_line"]
