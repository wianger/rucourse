from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.table import Table

from .collector import collect_courses_async
from .logging_utils import configure_logging
from .paths import CoursePaths
from .runner import CourseRunner
from .settings import CourseSettings, load_settings, migrate_settings, write_settings
from .ui import RunDashboard

console = Console()
app = typer.Typer(
    help="Automated RUC course selection. Start with `ruccourse doctor`.",
    add_completion=False,
    invoke_without_command=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)
config_app = typer.Typer(help="Read and change settings.", add_completion=False)
app.add_typer(config_app, name="config")


def _run_async(coro: Coroutine[Any, Any, object]) -> None:
    """Run *coro*, turning expected failures into a one-line message.

    A missing course list or an expired session is user error, not a bug, and
    should not greet the user with a traceback.
    """
    try:
        asyncio.run(coro)
    except KeyboardInterrupt:
        # The runner has already logged how far it got; do not bury that under
        # a traceback the user did not ask for.
        console.print("\nInterrupted.")
        raise typer.Exit(130) from None
    except (ValueError, RuntimeError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from None


def _settings_overrides(requests_per_second: float | None) -> dict[str, Any]:
    if requests_per_second is None:
        return {}
    return {"requests_per_second": requests_per_second}


def _add_check(table: Table, name: str, ok: bool, remedy: str) -> None:
    table.add_row(
        name,
        "[green]ok[/green]" if ok else "[red]missing[/red]",
        "" if ok else remedy,
    )


def _paths_table(paths: CoursePaths) -> Table:
    table = Table("Item", "Path")
    table.add_row("config", str(paths.config_file))
    table.add_row("courses", str(paths.courses_file))
    table.add_row("headers", str(paths.headers_file))
    table.add_row("log", str(paths.log_file))
    table.add_row("login config", str(paths.login_paths.config_file))
    table.add_row("login state", str(paths.login_paths.state_dir))
    table.add_row("ring", str(paths.package_ring_file))
    return table


@app.command()
def run(
    warmup: Annotated[
        bool, typer.Option("--warmup", help="Skip the idle window at startup.")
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
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Skip the risk confirmation prompt.")
    ] = False,
) -> None:
    """Run the selection loop until every course is resolved."""
    paths = CoursePaths.create(config_dir)
    settings = load_settings(paths, _settings_overrides(requests_per_second))
    configure_logging(paths.log_file, verbose=verbose, debug=debug, console=console)
    # --verbose/--debug mean the user wants the raw log stream, not a table.
    dashboard = RunDashboard(console, enabled=not (verbose or debug))
    _run_async(_run(paths, settings, warmup=warmup, assume_yes=yes, dash=dashboard))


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
def check(
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Verify the course list, headers and saved session before a real run."""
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
    """Check the setup and say what to do about anything missing."""
    paths = CoursePaths.create(config_dir)
    settings = load_settings(paths)
    table = Table("Check", "Status", "Next step")
    _add_check(table, "config", paths.config_file.exists(), "ruccourse config migrate")
    _add_check(table, "courses", paths.courses_file.exists(), "ruccourse collect")
    _add_check(table, "headers", paths.headers_file.exists(), "ruccourse collect")
    _add_check(
        table,
        "login state",
        paths.login_paths.storage_state_path("jw").exists(),
        "ruclogin login",
    )
    _add_check(
        table,
        "playwright",
        find_spec("playwright") is not None,
        "uv run playwright install chromium",
    )
    table.add_row("requests_per_second", str(settings.requests_per_second), "")
    console.print(table)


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


async def _check(paths: CoursePaths, settings: CourseSettings) -> None:
    message = await CourseRunner(paths=paths, settings=settings).check()
    console.print(message)
    console.print("[green]All checks passed.[/green]")


async def _run(
    paths: CoursePaths,
    settings: CourseSettings,
    *,
    warmup: bool,
    assume_yes: bool = False,
    dash: RunDashboard | None = None,
) -> None:
    if not assume_yes:
        console.print(
            "[bold yellow]Students have been penalised for using automated "
            "course selection tools. If you cannot assess that risk yourself, "
            "stop here.[/bold yellow]"
        )
        if not typer.confirm("I understand the risk. Continue?", default=True):
            raise typer.Exit()
    console.print("Press Ctrl+C at any time to stop; progress is summarised on exit.")
    runner = CourseRunner(paths=paths, settings=settings, dashboard=dash)
    await runner.run(warmup=warmup)


def entry_point() -> None:
    app()
