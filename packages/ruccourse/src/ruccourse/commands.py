"""What the commands do, apart from parsing their arguments.

`cli.py` turns flags into calls; this turns calls into a night, a rehearsal
or a one-line failure. Kept apart so the orchestration can be read -- and
called from a test -- without typer in the way.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from datetime import datetime, timedelta
from tempfile import TemporaryDirectory
from typing import Any, cast

import typer
from rich.console import Console

from .clock import Clock, SystemClock
from .courses import load_courses, load_headers
from .paths import CoursePaths
from .preflight import PreFlight
from .present import confirm_the_risk, print_report, print_simulation
from .runner import CourseRunner
from .settings import CourseSettings
from .simulation import (
    FakeClock,
    demo_courses,
    plausible_system,
    run_simulation,
)
from .ui import RunDashboard

console = Console()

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


def run_async[T](coro: Coroutine[Any, Any, T]) -> T:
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


def parse_until(value: str | None, clock: Clock | None = None) -> datetime | None:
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


def settings_overrides(requests_per_second: float | None) -> dict[str, Any]:
    if requests_per_second is None:
        return {}
    return {"requests_per_second": requests_per_second}


async def run_night(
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
        print_report(console, report)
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
    confirm_the_risk(console, assume_yes=assume_yes)
    console.print("Press Ctrl+C at any time to stop; progress is summarised on exit.")
    runner = CourseRunner.create(
        paths=paths, settings=settings, dashboard=dash, deadline=deadline
    )
    await runner.run(burst=burst)


async def rehearse(
    paths: CoursePaths,
    settings: CourseSettings,
    *,
    deadline: datetime | None = None,
    dash: RunDashboard | None = None,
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
    # The same screen a real run shows, fast-forwarded: what you read in a
    # rehearsal is literally what you will read at night. The dashboard ticks
    # on the rehearsal's clock, so the frame keeps up with the jumps.
    dashboard = dash or RunDashboard(console, enabled=True, clock=clock)
    with TemporaryDirectory(prefix="ruccourse-simulate-") as scratch:
        report = await run_simulation(
            paths=CoursePaths.create(scratch),
            settings=settings,
            courses=courses,
            clock=clock,
            system=plausible_system(clock, courses, settings=settings),
            for_seconds=for_seconds,
            headers=headers,
            dashboard=dashboard,
        )
    print_simulation(console, report)
