from __future__ import annotations

import sys

import typer
from rich.console import Console, Group, RenderableType
from rich.text import Text

from . import theme
from .paths import CoursePaths
from .preflight import Finding, PreFlightReport, Severity
from .simulation import SimulationReport


def has_a_terminal() -> bool:
    """Whether there is anyone to prompt.

    A prompt opened without one reaches EOF at once and exits saying only
    "Aborted.", so every prompt asks this first and explains itself instead.
    """
    return sys.stdin.isatty()


def _glyph(finding: Finding) -> Text:
    if finding.ok:
        return Text(theme.OK, style=theme.STYLE_OK)
    if finding.severity is Severity.FATAL:
        return Text(theme.BLOCKED, style=theme.STYLE_BLOCKED)
    return Text(theme.WARNING, style=theme.STYLE_WARNING)


def checklist(report: PreFlightReport) -> RenderableType:
    """The pre-flight as a list read top-down: what blocks the night stands
    out, the remedy sits under it, and what merely warns is a footnote."""
    grid = theme.table("", "Check", "Detail")
    grid.show_header = False
    grid.columns[2].overflow = "fold"
    for finding in report.findings:
        grid.add_row(
            _glyph(finding),
            Text(finding.name, style=theme.STYLE_TITLE),
            finding.detail,
        )
        if not finding.ok and finding.remedy:
            grid.add_row("", "", Text(f"→ {finding.remedy}", style=theme.STYLE_DIM))
    return grid


def print_report(console: Console, report: PreFlightReport) -> None:
    console.print(theme.frame(checklist(report), "Pre-flight"))
    if report.sound:
        console.print(theme.status(theme.OK, theme.STYLE_OK, "Ready to run."))
        return
    blockers = len(report.blockers)
    verdict = theme.status(theme.BLOCKED, theme.STYLE_BLOCKED, "Not ready.")
    verdict.append(
        f" {blockers} blocker{'s' if blockers != 1 else ''} would waste the "
        "whole night.",
        style="",
    )
    console.print(verdict)


def paths_table(paths: CoursePaths) -> RenderableType:
    table = theme.table("Item", "Path")
    table.add_row("config", str(paths.config_file))
    table.add_row("courses", str(paths.courses_file))
    table.add_row("headers", str(paths.headers_file))
    table.add_row("log", str(paths.log_file))
    table.add_row("records", str(paths.runs_dir))
    table.add_row("login config", str(paths.login_paths.config_file))
    table.add_row("login state", str(paths.login_paths.state_dir))
    table.add_row("ring", str(paths.package_ring_file))
    return theme.frame(table, "Paths")


def settings_table(settings: dict[str, object]) -> RenderableType:
    table = theme.table("Setting", "Value")
    for key, value in settings.items():
        table.add_row(key, Text(str(value), style=theme.STYLE_NUMBER))
    return theme.frame(table, "Settings")


def courses_table(courses: list[tuple[int, str, str]]) -> RenderableType:
    """(position, name, semester), in Preference position order."""
    table = theme.table("#", "Course", "Semester", numbers=("#",))
    for position, name, semester in courses:
        table.add_row(Text(str(position), style=theme.STYLE_DIM), name, semester)
    return Group(
        theme.frame(table, "Courses"),
        Text(
            "Position 1 gets the largest share of requests; "
            "`ruccourse courses move` reorders.",
            style=theme.STYLE_DIM,
        ),
    )


def print_simulation(console: Console, report: SimulationReport) -> None:
    # The same breakdown a real run logs, so what you read in a rehearsal is
    # what you will read in the morning.
    table = theme.table("Course", "Requests", "What came back", numbers=("Requests",))
    for name, requests, breakdown in report.per_course:
        table.add_row(name, str(requests), breakdown)
    console.print(theme.frame(table, "Rehearsal"))
    console.print(
        f"[{theme.STYLE_DIM}]{max(len(report.warm_ups) - 1, 0)} round(s) warmed, "
        f"{len(report.checks)} session check(s).[/{theme.STYLE_DIM}]"
    )
    if report.selected:
        won = theme.status(theme.OK, theme.STYLE_OK, "Won:")
        won.append(
            f" {', '.join(report.selected)} -- a seat was released mid-round "
            "and taken in the same round.",
            style="",
        )
        console.print(won)
    for line in report.wins:
        console.print(f"[{theme.STYLE_DIM}]{line}[/{theme.STYLE_DIM}]")
    if report.pending:
        console.print(
            f"[{theme.STYLE_DIM}]Still pending: "
            f"{', '.join(report.pending)}[/{theme.STYLE_DIM}]"
        )
    console.print(
        f"[{theme.STYLE_DIM}]A rehearsal only. The real academic system is "
        "slower, less predictable, and counts what you send."
        f"[/{theme.STYLE_DIM}]"
    )


def step(console: Console, number: int, total: int, title: str) -> None:
    """A `setup` step header, in the same frame as everything else."""
    console.print()
    console.print(
        Text.assemble(
            (f"Step {number} of {total}", theme.STYLE_TITLE),
            (f"  {title}", ""),
        )
    )


def confirm_the_risk(console: Console, *, assume_yes: bool) -> None:
    """Make sure somebody has accepted what a real run means, or stop."""
    if assume_yes:
        return
    console.print(
        f"[{theme.STYLE_WARNING} bold]Students have been penalised for using "
        "automated course selection tools. If you cannot assess that risk "
        f"yourself, stop here.[/{theme.STYLE_WARNING} bold]\n"
        f"[{theme.STYLE_DIM}]Pass --yes to skip this prompt.[/{theme.STYLE_DIM}]"
    )
    if not has_a_terminal():
        # A prompt with no terminal aborts the instant it opens, which is
        # a confusing way to be told that accepting a risk requires
        # somebody to accept it.
        console.print(
            f"[{theme.STYLE_BLOCKED}]No terminal to confirm at.[/{theme.STYLE_BLOCKED}]"
            " Pass --yes if you accept the risk above."
        )
        raise typer.Exit(1)
    if not typer.confirm("I understand the risk. Continue?", default=True):
        raise typer.Exit()
