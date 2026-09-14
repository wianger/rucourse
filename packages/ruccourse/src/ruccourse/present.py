from __future__ import annotations

import sys

import typer
from rich.console import Console, Group, RenderableType
from rich.panel import Panel
from rich.text import Text

from . import theme
from .paths import CoursePaths
from .preflight import Finding, PreFlightReport, Severity
from .simulation import SimulationReport
from .tuning import Advice, Evidence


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


def verdict(report: PreFlightReport) -> Text:
    """The one line under the checklist."""
    if report.sound:
        return theme.status(theme.OK, theme.STYLE_OK, "Ready to run.")
    blockers = len(report.blockers)
    line = theme.status(theme.BLOCKED, theme.STYLE_BLOCKED, "Not ready.")
    line.append(
        f" {blockers} blocker{'s' if blockers != 1 else ''} would waste the "
        "whole night.",
        style="",
    )
    return line


def print_report(console: Console, report: PreFlightReport) -> None:
    console.print(theme.frame(checklist(report), "Pre-flight"))
    console.print(verdict(report))


RISK = (
    "Students have been penalised for using automated course selection "
    "tools. If you cannot assess that risk yourself, stop here."
)


def paths_table(paths: CoursePaths) -> RenderableType:
    table = theme.table("Item", "Path")
    # The path is the whole point of the row; an ellipsis in it cannot be
    # copied from. Fold rather than crop, as the pre-flight checklist does.
    table.columns[1].overflow = "fold"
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


REORDER_NOTE = Text(
    "Position 1 gets the largest share of requests; `ruccourse courses move` reorders.",
    style=theme.STYLE_DIM,
)


def courses_table(courses: list[tuple[int, str, str]]) -> Panel:
    """(position, name, semester), in Preference position order. Every
    Course in a list shares one Semester code, so it is the title, not a
    column -- and a column only when a list is somehow mixed."""
    semesters = {semester for _, _, semester in courses}
    mixed = len(semesters) > 1
    columns = ("#", "Course", "Semester") if mixed else ("#", "Course")
    table = theme.table(*columns, numbers=("#",))
    for position, name, semester in courses:
        cells = [
            Text(str(position), style=theme.STYLE_DIM),
            Text(name, style=theme.STYLE_COURSE),
        ]
        if mixed:
            cells.append(Text(semester))
        table.add_row(*cells)
    title = (
        "Courses" if mixed or not semesters else f"Courses · {next(iter(semesters))}"
    )
    return theme.frame(table, title)


def print_simulation(console: Console, report: SimulationReport) -> None:
    """What a rehearsal knows that a real run does not: the closing panel has
    already said the rest, in the same words a real run will use."""
    console.print(
        f"[{theme.STYLE_DIM}]{max(len(report.warm_ups) - 1, 0)} round(s) warmed, "
        f"{len(report.checks)} session check(s)"
        f"{f', {len(report.reauths)} sign-in(s)' if report.reauths else ''}."
        f"[/{theme.STYLE_DIM}]"
    )
    if report.selected:
        console.print(
            f"[{theme.STYLE_DIM}]A seat was released mid-round and taken in the "
            f"same round -- the simulator's doing, not a promise.[/{theme.STYLE_DIM}]"
        )


def tuning_report(evidence: Evidence, advice: list[Advice]) -> RenderableType:
    """The evidence in one line, then each finding with its command."""
    head = Text(
        f"{evidence.runs} run(s), {evidence.rounds} Round(s), "
        f"{sum(evidence.outcomes.values())} replies on record.",
        style=theme.STYLE_DIM,
    )
    lines: list[RenderableType] = [head]
    for item in advice:
        lines.append(
            Text.assemble((f"{theme.PENDING} ", theme.STYLE_NAME), item.finding)
        )
        if item.command:
            lines.append(
                Text.assemble(
                    ("    → ", theme.STYLE_DIM), (item.command, theme.STYLE_NAME)
                )
            )
    lines.append(
        Text("Nothing is changed for you; each → is a command to run.", style="dim")
    )
    return theme.frame(Group(*lines), "Tune")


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
    console.print(Text(RISK, style=f"bold {theme.STYLE_WARNING}"))
    console.print(Text("Pass --yes to skip this prompt.", style=theme.STYLE_DIM))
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
