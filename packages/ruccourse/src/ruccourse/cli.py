from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from ruclogin.cli import sign_in

from .clock import ServerClock
from .collector import collect_courses_async
from .commands import (
    EXPECTED_FAILURES,
    check_order,
    console,
    parse_from,
    parse_until,
    rehearse,
    run_async,
    run_night,
    settings_overrides,
)
from .courses import load_courses, move_course, remove_course
from .logging_utils import configure_logging
from .paths import CoursePaths
from .preflight import PreFlight, PreFlightReport
from .present import (
    REORDER_NOTE,
    courses_table,
    paths_table,
    print_report,
    settings_table,
    step,
    tuning_report,
)
from .settings import load_settings, migrate_settings, set_setting
from .tuning import advise, gather
from .ui import RunDashboard
from .window import RoundWindow

ConfigDir = Annotated[
    Path | None,
    typer.Option(
        "--config-dir",
        envvar="RUCCOURSE_CONFIG_DIR",
        help="Use a self-contained state directory.",
    ),
]


AsJson = Annotated[
    bool, typer.Option("--json", help="Print JSON instead of a table, for scripts.")
]


def _emit_json(data: object) -> None:
    typer.echo(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def _show_version(value: bool) -> None:
    if value:
        from importlib.metadata import version

        console.print(f"ruccourse {version('ruccourse')}")
        raise typer.Exit()


app = typer.Typer(
    help=(
        "Automated RUC course selection. `ruccourse` alone opens the app; "
        "every subcommand also works on its own."
    ),
    add_completion=False,
    invoke_without_command=True,
    context_settings={"help_option_names": ["-h", "--help"]},
)


@app.callback()
def main(
    ctx: typer.Context,
    config_dir: ConfigDir = None,
    _version: Annotated[
        bool,
        typer.Option("--version", callback=_show_version, is_eager=True),
    ] = False,
) -> None:
    """The front door for a person: sign in, capture, run, all in one window."""
    if ctx.invoked_subcommand is not None:
        return
    from .tui import RuccourseApp

    paths = CoursePaths.create(config_dir)
    # The app has its own log pane; the console handler would draw over it.
    configure_logging(paths.log_file, console=Console(file=open(os.devnull, "w")))  # noqa: SIM115
    RuccourseApp(paths).run()


# Bare `config` and `courses` list, as they do in the app: a person who types
# the noun wants to see the thing, not a usage error.
config_app = typer.Typer(
    help="Read and change settings. Alone, lists them.",
    add_completion=False,
    invoke_without_command=True,
)
app.add_typer(config_app, name="config")
courses_app = typer.Typer(
    help="Inspect and reorder the captured course list. Alone, lists it.",
    add_completion=False,
    invoke_without_command=True,
)
app.add_typer(courses_app, name="courses")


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
    config_dir: ConfigDir = None,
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
    start: Annotated[
        str | None,
        typer.Option(
            "--from",
            help="Aim the first round at the first mark at or after this time "
            "(HH:MM or YYYY-MM-DD HH:MM) instead of the next one.",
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
    settings = load_settings(paths, settings_overrides(requests_per_second))
    configure_logging(paths.log_file, verbose=verbose, debug=debug, console=console)
    stop_time, start_time = parse_until(until), parse_from(start)
    check_order(start_time, stop_time)
    if burst and start_time is not None:
        msg = "--burst sends at startup; --from says not to. Pick one."
        raise typer.BadParameter(msg)
    if simulate:
        run_async(rehearse(paths, settings, stop_time=stop_time, start_time=start_time))
        return
    # --verbose/--debug mean the user wants the raw log stream, not a table.
    dashboard = RunDashboard(
        console, enabled=console.is_terminal and not (verbose or debug)
    )
    run_async(
        run_night(
            paths,
            settings,
            burst=burst,
            assume_yes=yes,
            force=force,
            dash=dashboard,
            stop_time=stop_time,
            start_time=start_time,
        )
    )


@app.command()
def collect(
    trace: Annotated[
        bool, typer.Option("--trace", help="Record a Playwright trace for debugging.")
    ] = False,
    replace: Annotated[
        bool,
        typer.Option(
            "--replace",
            help="Start the list afresh instead of adding to the saved one.",
        ),
    ] = False,
    config_dir: ConfigDir = None,
) -> None:
    """Capture course payloads by clicking each course once in a browser.

    New courses are added after the ones already on the list; a course already
    there is left where it is. A capture for another semester replaces the
    list, as does `--replace`.
    """
    paths = CoursePaths.create(config_dir)
    configure_logging(paths.log_file, verbose=True, console=console)
    run_async(collect_courses_async(paths=paths, trace=trace, replace=replace))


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
    config_dir: ConfigDir = None,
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
    config_dir: ConfigDir = None,
) -> None:
    """First run, in one go: sign in, capture courses, check the setup.

    Stops at the first step that fails, and ends by saying what to run next
    rather than running it -- a rehearsal is worth reading on its own.
    """
    paths = CoursePaths.create(config_dir)
    configure_logging(paths.log_file, verbose=True, console=console)
    step(console, 1, 3, "sign in.")
    sign_in(paths.login_paths)
    step(console, 2, 3, "capture the courses you want.")
    captured = run_async(collect_courses_async(paths=paths))
    if not captured:
        console.print(
            "[red]No courses captured.[/red] Run `ruccourse collect` and click "
            "each course you want once, then `ruccourse doctor`."
        )
        raise typer.Exit(1)
    step(console, 3, 3, "check the setup.")
    report = PreFlight(paths=paths, settings=load_settings(paths)).offline()
    print_report(console, report)
    if not report.sound:
        raise typer.Exit(1)
    console.print(
        "\n[bold]Next:[/bold] `uv run ruccourse run --simulate` rehearses a night "
        "in a few seconds, then `uv run ruccourse run` for the real thing."
    )


@app.command()
def check(
    config_dir: ConfigDir = None,
    as_json: AsJson = False,
) -> None:
    """Ask the academic system whether the saved session still works.

    The online counterpart to `doctor`: this one makes a network request and
    reads the course list and headers, so it catches an expired session or a
    stale courses.json. Run it shortly before a real run.
    """
    paths = CoursePaths.create(config_dir)
    settings = load_settings(paths)
    configure_logging(paths.log_file, verbose=not as_json, console=console)
    report = run_async(PreFlight(paths=paths, settings=settings).online())
    _report(report, as_json=as_json)


@app.command()
def tune(
    config_dir: ConfigDir = None,
) -> None:
    """Read the Round records and say what to change about the aim.

    Never changes a setting itself: each finding names the `config` command
    that would.
    """
    paths = CoursePaths.create(config_dir)
    evidence = gather(paths.runs_dir, paths.rehearsals_dir)
    console.print(tuning_report(evidence, advise(evidence, load_settings(paths))))


@app.command()
def paths(
    config_dir: ConfigDir = None,
) -> None:
    """Show where config, course list, headers and logs live."""
    console.print(paths_table(CoursePaths.create(config_dir)))


@app.command()
def doctor(
    config_dir: ConfigDir = None,
    as_json: AsJson = False,
) -> None:
    """List what the setup is missing, offline.

    Only looks at files and installed packages -- nothing is sent anywhere. Use
    `check` to find out whether the saved session is still any good.
    """
    paths = CoursePaths.create(config_dir)
    settings = load_settings(paths)
    report = PreFlight(paths=paths, settings=settings).offline()
    if as_json:
        _report(report, as_json=True)
    print_report(console, report)
    console.print(
        f"[dim]Rounds: {RoundWindow(settings, ServerClock()).schedule()}.\n"
        "`ruccourse check` verifies the session against the server.[/dim]"
    )
    if not report.sound:
        raise typer.Exit(1)


@config_app.command("migrate")
def config_migrate(
    config_dir: ConfigDir = None,
) -> None:
    """Write a config file with the current (default) values."""
    changed = migrate_settings(CoursePaths.create(config_dir))
    console.print("Config written." if changed else "Config already exists.")


@config_app.callback()
def config_main(
    ctx: typer.Context,
    config_dir: ConfigDir = None,
    as_json: AsJson = False,
) -> None:
    if ctx.invoked_subcommand is None:
        config_list(config_dir=config_dir, as_json=as_json)


@config_app.command("list")
def config_list(
    config_dir: ConfigDir = None,
    as_json: AsJson = False,
) -> None:
    """Show every setting and its current value."""
    settings = load_settings(CoursePaths.create(config_dir))
    if as_json:
        _emit_json(settings.model_dump())
        return
    console.print(settings_table(settings.model_dump()))


@config_app.command("get")
def config_get(
    key: str,
    config_dir: ConfigDir = None,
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
    config_dir: ConfigDir = None,
) -> None:
    """Change one setting and save it."""
    stored = set_setting(CoursePaths.create(config_dir), key, value)
    console.print(f"{key} = {stored}")


@courses_app.callback()
def courses_main(
    ctx: typer.Context,
    config_dir: ConfigDir = None,
    as_json: AsJson = False,
) -> None:
    if ctx.invoked_subcommand is None:
        courses_list(config_dir=config_dir, as_json=as_json)


@courses_app.command("list")
def courses_list(
    config_dir: ConfigDir = None,
    as_json: AsJson = False,
) -> None:
    """Show the captured courses, in the order they will be tried."""
    paths = CoursePaths.create(config_dir)
    entries = load_courses(paths)
    if as_json:
        _emit_json(
            [
                {"position": c.row, "name": c.name, "semester": c.semester_code}
                for c in entries
            ]
        )
        return
    if not entries:
        console.print("No courses captured yet. Run `ruccourse collect`.")
        return
    console.print(
        courses_table(
            [(course.row, course.name, course.semester_label) for course in entries]
        )
    )
    console.print(REORDER_NOTE)


@courses_app.command("remove")
def courses_remove(
    position: Annotated[int, typer.Argument(help="Row number from `courses list`.")],
    config_dir: ConfigDir = None,
) -> None:
    """Drop one course from the list without re-running collect."""
    dropped = remove_course(CoursePaths.create(config_dir), position)
    console.print(f"Removed {dropped.name}.")


@courses_app.command("move")
def courses_move(
    position: Annotated[int, typer.Argument(help="Row number from `courses list`.")],
    to: Annotated[int, typer.Argument(help="New row number.")],
    config_dir: ConfigDir = None,
) -> None:
    """Reorder the list. Position 1 is the course you most want."""
    moved = move_course(CoursePaths.create(config_dir), position, to)
    console.print(f"Moved {moved.name} to position {to}.")


def _report(report: PreFlightReport, *, as_json: bool) -> None:
    """A pre-flight, printed, with the exit code its verdict deserves."""
    if as_json:
        _emit_json(
            {
                "sound": report.sound,
                "findings": [asdict(finding) for finding in report.findings],
            }
        )
    else:
        print_report(console, report)
    raise typer.Exit(0 if report.sound else 1)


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
