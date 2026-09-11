from __future__ import annotations

import asyncio
import sys
from collections.abc import Coroutine
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Any, cast

import typer
from rich.console import Console
from rich.table import Table
from ruclogin.cli import sign_in

from .clock import Clock, ServerClock, SystemClock
from .collector import collect_courses_async
from .course import renumber
from .courses import load_courses, load_headers, save_courses
from .logging_utils import configure_logging
from .paths import CoursePaths
from .preflight import Finding, PreFlight, PreFlightReport, Severity
from .runner import CourseRunner
from .settings import CourseSettings, load_settings, migrate_settings, write_settings
from .simulation import (
    FakeClock,
    SimulationReport,
    demo_courses,
    plausible_system,
    run_simulation,
)
from .ui import RunDashboard
from .window import RoundWindow


def _has_a_terminal() -> bool:
    """Whether there is anyone to prompt.

    A prompt opened without one reaches EOF at once and exits saying only
    "Aborted.", so every prompt asks this first and explains itself instead.
    """
    return sys.stdin.isatty()


console = Console()
app = typer.Typer(
    help="Automated RUC course selection. Start with `ruccourse doctor`.",
    add_completion=False,
    invoke_without_command=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)
config_app = typer.Typer(help="Read and change settings.", add_completion=False)
app.add_typer(config_app, name="config")
courses_app = typer.Typer(
    help="Inspect and reorder the captured course list.", add_completion=False
)
app.add_typer(courses_app, name="courses")


# Failures a user can act on: a missing course list, an expired session, a
# network that is down. Not bugs.
EXPECTED_FAILURES = (ValueError, RuntimeError, TimeoutError, OSError)


def _expected_messages(exc: BaseException) -> list[str]:
    """Messages from *exc*, flattening exception groups; empty if unexpected."""
    if isinstance(exc, BaseExceptionGroup):
        group = cast(BaseExceptionGroup[BaseException], exc)
        return [
            message
            for nested in group.exceptions
            for message in _expected_messages(nested)
        ]
    return [str(exc)] if isinstance(exc, EXPECTED_FAILURES) else []


def _run_async[T](coro: Coroutine[Any, Any, T]) -> T:
    """Run *coro*, turning expected failures into a one-line message.

    A missing course list or an expired session is user error, not a bug, and
    should not greet the user with a traceback.
    """
    try:
        return asyncio.run(coro)
    except KeyboardInterrupt:
        # The runner has already logged how far it got; do not bury that under
        # a traceback the user did not ask for.
        console.print("\nInterrupted.")
        raise typer.Exit(130) from None
    except (BaseExceptionGroup, *EXPECTED_FAILURES) as exc:
        # Groups are unwrapped because a failure inside the run's TaskGroup
        # arrives wrapped, and a plain `except RuntimeError` walks straight past
        # it into a traceback. Anything unexpected still raises: that is a bug,
        # and hiding it behind a tidy one-line message helps nobody.
        messages = _expected_messages(exc)
        if not messages:
            raise
        for message in messages:
            console.print(f"[red]{message}[/red]")
        raise typer.Exit(1) from None


def _parse_until(value: str | None, clock: Clock | None = None) -> datetime | None:
    """Read --until as a clock time today, or a full date and time.

    A stop time is local: `--until 08:00` means eight o'clock here, not on the
    academic system's clock. See ADR-0002.
    """
    if value is None:
        return None
    clock = clock or SystemClock()
    for pattern in ["%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%H:%M"]:
        try:
            parsed = datetime.strptime(value, pattern)
        except ValueError:
            continue
        if pattern != "%H:%M":
            return parsed
        now = clock.now()
        today = now.replace(
            hour=parsed.hour, minute=parsed.minute, second=0, microsecond=0
        )
        # A bare time that has already passed means the coming one, not a
        # deadline in the past that would stop the run immediately.
        return today if today > now else today + timedelta(days=1)
    msg = f"--until must be HH:MM or YYYY-MM-DD HH:MM, got {value!r}"
    raise typer.BadParameter(msg)


def _settings_overrides(requests_per_second: float | None) -> dict[str, Any]:
    if requests_per_second is None:
        return {}
    return {"requests_per_second": requests_per_second}


def _status(finding: Finding) -> str:
    if finding.ok:
        return "[green]ok[/green]"
    if finding.severity is Severity.FATAL:
        return "[red]blocked[/red]"
    return "[yellow]warning[/yellow]"


def _print_report(report: PreFlightReport) -> None:
    table = Table("Check", "Status", "Detail", "Next step")
    for finding in report.findings:
        table.add_row(
            finding.name,
            _status(finding),
            finding.detail,
            "" if finding.ok else finding.remedy,
        )
    console.print(table)
    if report.sound:
        console.print("[green]Ready to run.[/green]")
        return
    console.print(
        "[red]Not ready.[/red] "
        f"{len(report.blockers)} of these would waste the whole night."
    )


def _paths_table(paths: CoursePaths) -> Table:
    table = Table("Item", "Path")
    table.add_row("config", str(paths.config_file))
    table.add_row("courses", str(paths.courses_file))
    table.add_row("headers", str(paths.headers_file))
    table.add_row("log", str(paths.log_file))
    table.add_row("records", str(paths.runs_dir))
    table.add_row("login config", str(paths.login_paths.config_file))
    table.add_row("login state", str(paths.login_paths.state_dir))
    table.add_row("ring", str(paths.package_ring_file))
    return table


@app.command()
def run(
    burst: Annotated[
        bool,
        typer.Option(
            "--burst", help="Send immediately at startup, ignoring the window."
        ),
    ] = False,
    verbose: Annotated[
        bool, typer.Option("--verbose", help="Show progress on the console.")
    ] = False,
    debug: Annotated[
        bool, typer.Option("--debug", help="Console debug logging and rich tracebacks.")
    ] = False,
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
    requests_per_second: Annotated[
        float | None,
        typer.Option("--rps", help="Override requests_per_second for this run."),
    ] = None,
    until: Annotated[
        str | None,
        typer.Option(
            "--until",
            help="Stop at this time (HH:MM or YYYY-MM-DD HH:MM) instead of running on.",
        ),
    ] = None,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Skip the risk confirmation prompt.")
    ] = False,
    simulate: Annotated[
        bool,
        typer.Option(
            "--simulate",
            help="Rehearse a night against a fake academic system. Sends nothing.",
        ),
    ] = False,
    force: Annotated[
        bool,
        typer.Option("--force", help="Start even if the pre-flight found a blocker."),
    ] = False,
) -> None:
    """Run the selection loop until every course is resolved.

    Requests go out in short rounds rather than continuously; `ruccourse config
    list` shows the rhythm. Courses are tried in the order they appear in
    `ruccourse courses`.

    The pre-flight runs first, every time, and refuses a setup that would waste
    the night -- a stale course list, an expired session. `--force` overrides
    it; `--simulate` skips it, since nothing real is being spent.
    """
    paths = CoursePaths.create(config_dir)
    settings = load_settings(paths, _settings_overrides(requests_per_second))
    configure_logging(paths.log_file, verbose=verbose, debug=debug, console=console)
    if simulate:
        _run_async(_simulate(paths, settings, deadline=_parse_until(until)))
        return
    # --verbose/--debug mean the user wants the raw log stream, not a table.
    dashboard = RunDashboard(console, enabled=not (verbose or debug))
    _run_async(
        _run(
            paths,
            settings,
            burst=burst,
            assume_yes=yes,
            force=force,
            dash=dashboard,
            deadline=_parse_until(until),
        )
    )


@app.command()
def collect(
    trace: Annotated[
        bool, typer.Option("--trace", help="Record a Playwright trace for debugging.")
    ] = False,
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Capture course payloads by clicking each course once in a browser."""
    paths = CoursePaths.create(config_dir)
    configure_logging(paths.log_file, verbose=True, console=console)
    _run_async(collect_courses_async(paths=paths, trace=trace))


@app.command()
def login(
    username: Annotated[
        str | None,
        typer.Option("--username", help="Save this username before signing in."),
    ] = None,
    password: Annotated[
        str | None,
        typer.Option("--password", help="Save this password to the system keyring."),
    ] = None,
    browser: Annotated[
        str | None,
        typer.Option("--browser", help="chromium (bundled), chrome or msedge."),
    ] = None,
    allow_plaintext_password: Annotated[
        bool,
        typer.Option(
            "--allow-plaintext-password",
            help="Fall back to the config file when no keyring is available.",
        ),
    ] = False,
    trace: Annotated[
        bool, typer.Option("--trace", help="Record a Playwright trace for debugging.")
    ] = False,
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Sign in and save the session. The same as `ruclogin login`."""
    # The login directory *this* tool reads from -- under --config-dir when
    # one is given -- not wherever `ruclogin` would put it on its own.
    sign_in(
        CoursePaths.create(config_dir).login_paths,
        username=username,
        password=password,
        browser=browser,
        allow_plaintext_password=allow_plaintext_password,
        trace=trace,
    )


@app.command()
def setup(
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """First run, in one go: sign in, capture courses, check the setup.

    Stops at the first step that fails, and ends by saying what to run next
    rather than running it -- a rehearsal is worth reading on its own.
    """
    paths = CoursePaths.create(config_dir)
    configure_logging(paths.log_file, verbose=True, console=console)
    console.print("[bold]Step 1 of 3:[/bold] sign in.")
    sign_in(paths.login_paths)
    console.print("\n[bold]Step 2 of 3:[/bold] capture the courses you want.")
    captured = _run_async(collect_courses_async(paths=paths))
    if not captured:
        console.print(
            "[red]No courses captured.[/red] Run `ruccourse collect` and click "
            "each course you want once, then `ruccourse doctor`."
        )
        raise typer.Exit(1)
    console.print("\n[bold]Step 3 of 3:[/bold] check the setup.")
    report = PreFlight(paths=paths, settings=load_settings(paths)).offline()
    _print_report(report)
    if not report.sound:
        raise typer.Exit(1)
    console.print(
        "\n[bold]Next:[/bold] `uv run ruccourse run --simulate` rehearses a night "
        "in a few seconds, then `uv run ruccourse run` for the real thing."
    )


@app.command()
def check(
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Ask the academic system whether the saved session still works.

    The online counterpart to `doctor`: this one makes a network request and
    reads the course list and headers, so it catches an expired session or a
    stale courses.json. Run it shortly before a real run.
    """
    paths = CoursePaths.create(config_dir)
    settings = load_settings(paths)
    configure_logging(paths.log_file, verbose=True, console=console)
    _run_async(_check(paths, settings))


@app.command()
def paths(
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Show where config, course list, headers and logs live."""
    console.print(_paths_table(CoursePaths.create(config_dir)))


@app.command()
def doctor(
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """List what the setup is missing, offline.

    Only looks at files and installed packages -- nothing is sent anywhere. Use
    `check` to find out whether the saved session is still any good.
    """
    paths = CoursePaths.create(config_dir)
    settings = load_settings(paths)
    report = PreFlight(paths=paths, settings=settings).offline()
    _print_report(report)
    console.print(
        f"[dim]Rounds: {RoundWindow(settings, ServerClock()).schedule()}.\n"
        "`ruccourse check` verifies the session against the server.[/dim]"
    )
    if not report.sound:
        raise typer.Exit(1)


@config_app.command("migrate")
def config_migrate(
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Write a config file with the current (default) values."""
    changed = migrate_settings(CoursePaths.create(config_dir))
    console.print("Config written." if changed else "Config already exists.")


@config_app.command("list")
def config_list(
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Show every setting and its current value."""
    settings = load_settings(CoursePaths.create(config_dir))
    table = Table("Key", "Value")
    for key, value in settings.model_dump().items():
        table.add_row(key, str(value))
    console.print(table)


@config_app.command("get")
def config_get(
    key: str,
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Print one setting."""
    settings = load_settings(CoursePaths.create(config_dir))
    data = settings.model_dump()
    if key not in data:
        raise typer.BadParameter(f"Unknown config key: {key}")
    console.print(data[key])


@config_app.command("set")
def config_set(
    key: str,
    value: str,
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Change one setting and save it."""
    paths = CoursePaths.create(config_dir)
    settings = load_settings(paths)
    data = settings.model_dump()
    if key not in data:
        raise typer.BadParameter(f"Unknown config key: {key}")
    current = data[key]
    if isinstance(current, bool):
        data[key] = value.lower() in {"1", "true", "yes", "y", "on"}
    elif isinstance(current, int):
        data[key] = int(value)
    elif isinstance(current, float):
        data[key] = float(value)
    else:
        data[key] = value
    write_settings(CourseSettings(**data), paths)
    console.print(f"{key} = {data[key]}")


@courses_app.command("list")
def courses_list(
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Show the captured courses, in the order they will be tried."""
    paths = CoursePaths.create(config_dir)
    entries = load_courses(paths)
    if not entries:
        console.print("No courses captured yet. Run `ruccourse collect`.")
        return
    table = Table("#", "Course", "Semester")
    for course in entries:
        table.add_row(str(course.row), course.name, course.semester_label)
    console.print(table)
    console.print("[dim]Earlier entries are tried first; reorder with `move`.[/dim]")


@courses_app.command("remove")
def courses_remove(
    position: Annotated[int, typer.Argument(help="Row number from `courses list`.")],
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Drop one course from the list without re-running collect."""
    paths = CoursePaths.create(config_dir)
    entries = load_courses(paths)
    if not 1 <= position <= len(entries):
        raise typer.BadParameter(f"No course at position {position}.")
    dropped = entries.pop(position - 1)
    entries = renumber(entries)
    save_courses(paths, entries)
    console.print(f"Removed {dropped.name}.")


@courses_app.command("move")
def courses_move(
    position: Annotated[int, typer.Argument(help="Row number from `courses list`.")],
    to: Annotated[int, typer.Argument(help="New row number.")],
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Reorder the list. Position 1 is the course you most want."""
    paths = CoursePaths.create(config_dir)
    entries = load_courses(paths)
    for index in [position, to]:
        if not 1 <= index <= len(entries):
            raise typer.BadParameter(f"No course at position {index}.")
    entries.insert(to - 1, entries.pop(position - 1))
    entries = renumber(entries)
    save_courses(paths, entries)
    console.print(f"Moved {entries[to - 1].name} to position {to}.")


async def _check(paths: CoursePaths, settings: CourseSettings) -> None:
    report = await PreFlight(paths=paths, settings=settings).online()
    _print_report(report)
    if not report.sound:
        raise typer.Exit(1)


async def _run(
    paths: CoursePaths,
    settings: CourseSettings,
    *,
    burst: bool,
    assume_yes: bool = False,
    force: bool = False,
    dash: RunDashboard | None = None,
    deadline: datetime | None = None,
) -> None:
    # Before the confirmation, not after: there is no point asking someone to
    # accept a risk on a run that cannot win anything.
    report = await PreFlight(paths=paths, settings=settings).online()
    if not report.sound:
        _print_report(report)
        if not force:
            console.print(
                "[dim]Fix the above, or pass --force if you are sure the "
                "pre-flight is the thing that is wrong.[/dim]"
            )
            raise typer.Exit(1)
        console.print("[yellow]Starting anyway, because --force was given.[/yellow]")
    elif report.advisories:
        for finding in report.advisories:
            console.print(f"[yellow]{finding.name}:[/yellow] {finding.detail}")
    if not assume_yes:
        console.print(
            "[bold yellow]Students have been penalised for using automated "
            "course selection tools. If you cannot assess that risk yourself, "
            "stop here.[/bold yellow]\n"
            "[dim]Pass --yes to skip this prompt.[/dim]"
        )
        if not _has_a_terminal():
            # A prompt with no terminal aborts the instant it opens, which is
            # a confusing way to be told that accepting a risk requires
            # somebody to accept it.
            console.print(
                "[red]No terminal to confirm at.[/red] Pass --yes if you accept "
                "the risk above."
            )
            raise typer.Exit(1)
        if not typer.confirm("I understand the risk. Continue?", default=True):
            raise typer.Exit()
    console.print("Press Ctrl+C at any time to stop; progress is summarised on exit.")
    runner = CourseRunner.create(
        paths=paths, settings=settings, dashboard=dash, deadline=deadline
    )
    await runner.run(burst=burst)


async def _simulate(
    paths: CoursePaths,
    settings: CourseSettings,
    *,
    deadline: datetime | None = None,
) -> None:
    """Rehearse a night in a few seconds, against a university that is not there.

    Uses the real course list when one has been captured and a demonstration
    pair when none has, so it answers a stranger's two questions at the two
    moments they arise: did this install, and would my night have worked.

    Runs against a throwaway state directory. The real `courses.json` is never
    written to by a rehearsal.
    """
    captured = bool(load_courses(paths))
    courses = load_courses(paths) or demo_courses()
    headers = load_headers(paths) if captured else None
    rounds = 3
    clock = FakeClock(datetime.now().replace(microsecond=0))
    for_seconds = (
        (deadline - clock.now()).total_seconds()
        if deadline is not None
        else rounds * settings.round_interval_minutes * 60
    )
    console.print(
        f"[bold]Simulating[/bold] {for_seconds / 60:.0f} minutes of rounds against a "
        "fake academic system.\n"
        f"[dim]{'Your captured courses' if captured else 'A demonstration list'}, "
        "your settings, no network. Nothing below reaches the university.[/dim]"
    )
    with TemporaryDirectory(prefix="ruccourse-simulate-") as scratch:
        report = await run_simulation(
            paths=CoursePaths.create(scratch),
            settings=settings,
            courses=courses,
            clock=clock,
            system=plausible_system(clock, courses, settings=settings),
            for_seconds=for_seconds,
            headers=headers,
        )
    _print_simulation(report)


def _print_simulation(report: SimulationReport) -> None:
    # The same breakdown a real run logs, so what you read in a rehearsal is
    # what you will read in the morning.
    table = Table("Course", "Requests", "What came back")
    for name, requests, breakdown in report.per_course:
        table.add_row(name, str(requests), breakdown)
    console.print(table)
    console.print(
        f"[dim]{max(len(report.warm_ups) - 1, 0)} round(s) warmed, "
        f"{len(report.checks)} session check(s).[/dim]"
    )
    if report.selected:
        console.print(
            f"[green]Won:[/green] {', '.join(report.selected)} -- a seat was "
            "released mid-round and taken in the same round."
        )
    for line in report.wins:
        console.print(f"[dim]{line}[/dim]")
    if report.pending:
        console.print(f"[dim]Still pending: {', '.join(report.pending)}[/dim]")
    console.print(
        "[dim]A rehearsal only. The real academic system is slower, less "
        "predictable, and counts what you send.[/dim]"
    )


def entry_point() -> None:
    """Run the CLI, keeping actionable failures off the traceback path.

    `_run_async` covers the commands that await something; this covers the
    ones that do their work synchronously, where a bad config file would
    otherwise arrive as a wall of red frames.
    """
    try:
        app()
    except EXPECTED_FAILURES as exc:
        console.print(f"[red]{exc}[/red]")
        # SystemExit, not typer.Exit: this is outside Click's runtime, which is
        # what turns a typer.Exit into an exit code. Raised here it simply
        # escapes, and the traceback it prints is the exact thing this function
        # exists to prevent.
        raise SystemExit(1) from None
