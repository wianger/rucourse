from __future__ import annotations

import sys

import typer
from rich.console import Console
from rich.table import Table

from .paths import CoursePaths
from .preflight import Finding, PreFlightReport, Severity
from .simulation import SimulationReport


def has_a_terminal() -> bool:
    """Whether there is anyone to prompt.

    A prompt opened without one reaches EOF at once and exits saying only
    "Aborted.", so every prompt asks this first and explains itself instead.
    """
    return sys.stdin.isatty()


def _status(finding: Finding) -> str:
    if finding.ok:
        return "[green]ok[/green]"
    if finding.severity is Severity.FATAL:
        return "[red]blocked[/red]"
    return "[yellow]warning[/yellow]"


def print_report(console: Console, report: PreFlightReport) -> None:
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


def paths_table(paths: CoursePaths) -> Table:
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


def print_simulation(console: Console, report: SimulationReport) -> None:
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


def confirm_the_risk(console: Console, *, assume_yes: bool) -> None:
    """Make sure somebody has accepted what a real run means, or stop."""
    if assume_yes:
        return
    console.print(
        "[bold yellow]Students have been penalised for using automated "
        "course selection tools. If you cannot assess that risk yourself, "
        "stop here.[/bold yellow]\n"
        "[dim]Pass --yes to skip this prompt.[/dim]"
    )
    if not has_a_terminal():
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
