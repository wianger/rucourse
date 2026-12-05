from __future__ import annotations

import sys

import typer
from rich.console import Console, RenderableType
from rich.panel import Panel
from rich.text import Text

from . import theme
from .paths import CoursePaths
from .preflight import Finding, PreFlightReport, Severity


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
    grid = theme.table("", "检查项", "详情")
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
        return theme.status(theme.OK, theme.STYLE_OK, "可以开始运行。")
    blockers = len(report.blockers)
    line = theme.status(theme.BLOCKED, theme.STYLE_BLOCKED, "还不能运行。")
    line.append(
        f"有 {blockers} 个致命问题，运行也是白跑。",
        style="",
    )
    return line


def print_report(console: Console, report: PreFlightReport) -> None:
    console.print(theme.frame(checklist(report), "启动前检查"))
    console.print(verdict(report))


RISK = "已有同学因使用自动选课工具受到处分。如果你不能自行判断风险，请不要继续。"


def paths_table(paths: CoursePaths) -> RenderableType:
    table = theme.table("项目", "路径")
    # The path is the whole point of the row; an ellipsis in it cannot be
    # copied from. Fold rather than crop, as the pre-flight checklist does.
    table.columns[1].overflow = "fold"
    table.add_row("config", str(paths.config_file))
    table.add_row("courses", str(paths.courses_file))
    table.add_row("headers", str(paths.headers_file))
    table.add_row("log", str(paths.log_file))
    table.add_row("登录配置", str(paths.login_paths.config_file))
    table.add_row("登录状态", str(paths.login_paths.state_dir))
    table.add_row("ring", str(paths.package_ring_file))
    return theme.frame(table, "路径")


def shown(key: str, value: object) -> str:
    """A setting as it may be printed: a password is shown to be set, never shown."""
    return "••••••••" if "password" in key and value else str(value)


def settings_table(settings: dict[str, object]) -> RenderableType:
    table = theme.table("设置", "值")
    for key, value in settings.items():
        table.add_row(key, Text(shown(key, value), style=theme.STYLE_NUMBER))
    return theme.frame(table, "设置")


REORDER_NOTE = Text(
    "每门课分到的请求一样多；`rucourse courses move` 可以调整顺序。",
    style=theme.STYLE_DIM,
)


def courses_table(courses: list[tuple[int, str, str]]) -> Panel:
    """(position, name, semester), in Preference position order. Every
    Course in a list shares one Semester code, so it is the title, not a
    column -- and a column only when a list is somehow mixed."""
    semesters = {semester for _, _, semester in courses}
    mixed = len(semesters) > 1
    columns = ("#", "课程", "学期") if mixed else ("#", "课程")
    table = theme.table(*columns, numbers=("#",))
    for position, name, semester in courses:
        cells = [
            Text(str(position), style=theme.STYLE_DIM),
            Text(name, style=theme.STYLE_COURSE),
        ]
        if mixed:
            cells.append(Text(semester))
        table.add_row(*cells)
    title = "课程" if mixed or not semesters else f"课程 · {next(iter(semesters))}"
    return theme.frame(table, title)


def step(console: Console, number: int, total: int, title: str) -> None:
    """A `setup` step header, in the same frame as everything else."""
    console.print()
    console.print(
        Text.assemble(
            (f"第 {number}/{total} 步", theme.STYLE_TITLE),
            (f"  {title}", ""),
        )
    )


def confirm_the_risk(console: Console, *, assume_yes: bool) -> None:
    """Make sure somebody has accepted what a real run means, or stop."""
    if assume_yes:
        return
    console.print(Text(RISK, style=f"bold {theme.STYLE_WARNING}"))
    console.print(Text("加 --yes 可以跳过这个确认。", style=theme.STYLE_DIM))
    if not has_a_terminal():
        # A prompt with no terminal aborts the instant it opens, which is
        # a confusing way to be told that accepting a risk requires
        # somebody to accept it.
        console.print(
            f"[{theme.STYLE_BLOCKED}]当前没有终端可以确认。[/{theme.STYLE_BLOCKED}]"
            "如果接受上面的风险，请加 --yes。"
        )
        raise typer.Exit(1)
    if not typer.confirm("我了解风险，继续吗？", default=True):
        raise typer.Exit()
