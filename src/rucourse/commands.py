"""What the commands do, apart from parsing their arguments.

`cli.py` turns flags into calls; this turns calls into a night or a one-line
failure. Kept apart so the orchestration can be read -- and
called from a test -- without typer in the way.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from datetime import datetime, timedelta
from typing import Any

import typer
from rich.console import Console

from .clock import Clock, SystemClock
from .paths import CoursePaths
from .preflight import PreFlight
from .present import confirm_the_risk, print_report
from .runner import CourseRunner
from .settings import CourseSettings
from .ui import RunDashboard

console = Console()

# Failures a user can act on: a missing course list, an expired session, a
# network that is down. Not bugs.
EXPECTED_FAILURES = (ValueError, RuntimeError, TimeoutError, OSError)


def run_async[T](coro: Coroutine[Any, Any, T]) -> T:
    """Run *coro*, turning expected failures into a one-line message.

    A missing course list or an expired session is user error, not a bug, and
    should not greet the user with a traceback.
    """
    try:
        return asyncio.run(coro)
    except typer.Exit:
        # A RuntimeError too, but a decision, not a failure.
        raise
    except typer.Abort:
        # Ctrl+C or end of input at a prompt.
        console.print("\n已取消。")
        raise typer.Exit(1) from None
    except KeyboardInterrupt:
        # The runner has already logged how far it got; do not bury that under
        # a traceback the user did not ask for.
        console.print("\n已中断。")
        raise typer.Exit(130) from None
    except EXPECTED_FAILURES as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from None


def parse_until(value: str | None, clock: Clock | None = None) -> datetime | None:
    """Read --until as a clock time today, or a full date and time.

    A stop time is local: `--until 08:00` means eight o'clock here, not on the
    academic system's clock. See ADR-0002.
    """
    return parse_clock_time(value, "--until", clock)


def parse_from(value: str | None, clock: Clock | None = None) -> datetime | None:
    """Read --from the same way: a Start time is on the same clock as a Stop
    time, because both are about the user's evening."""
    return parse_clock_time(value, "--from", clock)


def parse_clock_time(
    value: str | None, flag: str, clock: Clock | None = None
) -> datetime | None:
    if value is None:
        return None
    clock = clock or SystemClock()
    now = clock.now()
    for pattern in ["%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%H:%M"]:
        try:
            parsed = datetime.strptime(value, pattern)
        except ValueError:
            continue
        if pattern != "%H:%M":
            if parsed <= now:
                # Refused here rather than obeyed: a run that stops the
                # moment it starts is the sign of a mistyped date, and the
                # night it was meant to cover is still ahead.
                msg = f"{flag} {value!r} 已经过了（现在是 {now:%Y-%m-%d %H:%M}）"
                raise typer.BadParameter(msg)
            return parsed
        today = now.replace(
            hour=parsed.hour, minute=parsed.minute, second=0, microsecond=0
        )
        # A bare time that has already passed means the coming one, not a
        # stop_time in the past that would stop the run immediately.
        return today if today > now else today + timedelta(days=1)
    msg = f"{flag} 的格式应为 HH:MM 或 YYYY-MM-DD HH:MM，收到的是 {value!r}"
    raise typer.BadParameter(msg)


def check_order(start_time: datetime | None, stop_time: datetime | None) -> None:
    """`--from` after `--until` is a night of nothing; say so before it."""
    if start_time is not None and stop_time is not None and start_time >= stop_time:
        msg = (
            f"--from {start_time:%Y-%m-%d %H:%M} is not before "
            f"--until {stop_time:%Y-%m-%d %H:%M}"
        )
        raise typer.BadParameter(msg)


def settings_overrides(requests_per_second: float | None) -> dict[str, Any]:
    if requests_per_second is None:
        return {}
    return {"requests_per_second": requests_per_second}


async def run_night(
    paths: CoursePaths,
    settings: CourseSettings,
    *,
    assume_yes: bool = False,
    force: bool = False,
    dash: RunDashboard | None = None,
    stop_time: datetime | None = None,
    start_time: datetime | None = None,
) -> None:
    # Before the confirmation, not after: there is no point asking someone to
    # accept a risk on a run that cannot win anything.
    report = await PreFlight(paths=paths, settings=settings).online()
    if not report.sound:
        print_report(console, report)
        if not force:
            console.print(
                "[dim]请先解决上面的问题；确定是检查本身出错时，可以加 --force。[/dim]"
            )
            raise typer.Exit(1)
        console.print("[yellow]加了 --force，仍然启动。[/yellow]")
    elif report.advisories:
        for finding in report.advisories:
            console.print(f"[yellow]{finding.name}:[/yellow] {finding.detail}")
    confirm_the_risk(console, assume_yes=assume_yes)
    console.print("随时按 Ctrl+C 停止，退出时会显示汇总。")
    runner = CourseRunner(
        paths=paths,
        settings=settings,
        dashboard=dash,
        stop_time=stop_time,
        start_time=start_time,
        session_checked=report.session_valid,
    )
    await runner.run()
