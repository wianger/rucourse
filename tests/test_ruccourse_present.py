"""What the commands print, read back as plain text."""

from __future__ import annotations

from io import StringIO
from pathlib import Path

from rich.console import Console, RenderableType
from ruccourse import theme
from ruccourse.paths import CoursePaths
from ruccourse.preflight import Finding, PreFlightReport, Severity
from ruccourse.present import (
    REORDER_NOTE,
    courses_table,
    paths_table,
    print_report,
    settings_table,
)


def _plain(renderable: RenderableType, width: int = 80) -> str:
    console = Console(file=StringIO(), force_terminal=True, width=width, record=True)
    console.print(renderable)
    return console.export_text()


def _print(printer: object, *args: object) -> str:
    console = Console(file=StringIO(), force_terminal=True, width=80, record=True)
    printer(console, *args)  # type: ignore[operator]
    return console.export_text()


def test_pre_flight_reads_as_a_checklist_with_remedies_under_failures() -> None:
    report = PreFlightReport(
        [
            Finding("courses", True, Severity.FATAL, "2 captured"),
            Finding(
                "saved session",
                False,
                Severity.FATAL,
                "no saved session",
                "ruccourse login",
            ),
            Finding(
                "headers",
                False,
                Severity.ADVISORY,
                "none captured",
                "ruccourse collect",
            ),
        ]
    )
    out = _print(print_report, report)
    lines = out.splitlines()
    assert any(line.startswith(f"│ {theme.OK}  courses") for line in lines)
    assert any(line.startswith(f"│ {theme.BLOCKED}  saved session") for line in lines)
    assert any(line.startswith(f"│ {theme.WARNING}  headers") for line in lines)
    # The remedy sits under the failure it answers, and only there.
    session = next(i for i, line in enumerate(lines) if "saved session" in line)
    assert "→ ruccourse login" in lines[session + 1]
    assert out.count("→") == 2
    assert "Not ready. 1 blocker would waste the whole night." in out


def test_a_sound_pre_flight_says_so_in_one_line() -> None:
    report = PreFlightReport([Finding("courses", True, Severity.FATAL, "2 captured")])
    out = _print(print_report, report)
    assert f"{theme.OK} Ready to run." in out
    assert "→" not in out


def test_courses_table_shows_position_first_and_how_to_reorder() -> None:
    out = _plain(
        courses_table([(1, "高等数学", "2026-2027-1"), (2, "线性代数", "2026-2027-1")])
    )
    assert "Courses" in out
    assert "1  高等数学" in out
    assert "2  线性代数" in out
    assert "Position 1 gets the largest share" in _plain(REORDER_NOTE)


def test_settings_table_is_framed() -> None:
    out = _plain(settings_table({"requests_per_second": 2.0}))
    assert "Settings" in out
    assert "requests_per_second" in out
    assert "2.0" in out


def test_paths_are_folded_rather_than_cropped(tmp_path: Path) -> None:
    """A path is only useful whole; one ending in an ellipsis cannot be
    copied from, and the frame is narrow on purpose to force the choice."""
    deep = tmp_path / ("a-directory-with-a-long-name-" * 3) / "state"
    out = _plain(paths_table(CoursePaths.create(deep)), width=60)
    assert "…" not in out
    assert "".join(line.strip("│ ") for line in out.splitlines()).count("state") >= 5


def test_a_password_is_shown_to_be_set_and_never_shown() -> None:
    out = _plain(settings_table({"smtp_password": "AUTHCODE", "smtp_user": "me"}))
    assert "AUTHCODE" not in out
    assert "••••" in out
    assert "me" in out
