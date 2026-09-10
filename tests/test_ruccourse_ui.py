from datetime import datetime, timedelta
from io import StringIO

from rich.console import Console
from ruccourse.course import Course
from ruccourse.outcome import classify_result
from ruccourse.stats import RunStats
from ruccourse.ui import RunDashboard, format_duration


def _console(buffer: StringIO) -> Console:
    return Console(file=buffer, force_terminal=True, width=100, no_color=True)


def _stats() -> RunStats:
    stats = RunStats()
    course = Course.from_payload({"ktmc_name": "Algorithms"}, 0)
    stats.record(
        course, classify_result(course.name, {"errorCode": "eywxt.save.stuLimit.error"})
    )
    stats.record(course, classify_result(course.name, {"errorCode": "success"}))
    return stats


def test_format_duration() -> None:
    assert format_duration(9) == "9s"
    assert format_duration(75) == "1m15s"
    assert format_duration(3725) == "1h02m05s"


def test_dashboard_renders_a_row_per_course() -> None:
    buffer = StringIO()
    with RunDashboard(_console(buffer), enabled=True) as dashboard:
        dashboard.update(
            stats=_stats(),
            courses=[],
            elapsed=75.0,
            rate=2.0,
            idle_until=None,
        )
    output = buffer.getvalue()
    assert "Algorithms" in output
    assert "selected" in output
    assert "1m15s" in output


def test_dashboard_yields_the_terminal_while_paused() -> None:
    """A sign-in prompt has to be readable; the live table must step aside."""
    buffer = StringIO()
    with RunDashboard(_console(buffer), enabled=True) as dashboard:
        dashboard.update(
            stats=_stats(),
            courses=[],
            elapsed=1.0,
            rate=2.0,
            idle_until=None,
        )
        with dashboard.paused():
            assert dashboard._live is not None  # pyright: ignore[reportPrivateUsage]
            assert not dashboard._live.is_started  # pyright: ignore[reportPrivateUsage]
            dashboard.console.print("sign in here")
        assert dashboard._live.is_started  # pyright: ignore[reportPrivateUsage]
    assert "sign in here" in buffer.getvalue()


def test_dashboard_shows_the_countdown_while_idle() -> None:
    buffer = StringIO()
    next_run = datetime.now() + timedelta(seconds=90)
    with RunDashboard(_console(buffer), enabled=True) as dashboard:
        dashboard.update(
            stats=_stats(),
            courses=[],
            elapsed=10.0,
            rate=2.0,
            idle_until=next_run,
        )
    output = buffer.getvalue()
    assert "Idle" in output
    assert next_run.strftime("%H:%M:%S") in output


def test_disabled_dashboard_writes_nothing() -> None:
    buffer = StringIO()
    with RunDashboard(_console(buffer), enabled=False) as dashboard:
        dashboard.update(
            stats=_stats(),
            courses=[],
            elapsed=1.0,
            rate=2.0,
            idle_until=None,
        )
    assert buffer.getvalue() == ""


def test_dashboard_is_disabled_without_a_terminal() -> None:
    console = Console(file=StringIO(), force_terminal=False)
    assert RunDashboard(console, enabled=True).enabled is False
