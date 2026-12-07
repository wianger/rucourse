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
    """The pre-flight as a checklist, each failure's remedy under it."""
    grid = theme.table("", "检查项", "详情")
    grid.show_header = False
    grid.columns[2].overflow = "fold"
    for finding in report.findings:
        grid.add_row(
            _glyph(finding),
            Text(finding.name, style=theme.STYLE_TITLE),
            # Text, not a string: details carry paths and the server's words.
            Text(finding.detail),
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
    # Fold rather than crop: a path with an ellipsis cannot be copied.
    table.columns[1].overflow = "fold"
    for name, path in [
        ("config", paths.config_file),
        ("courses", paths.courses_file),
        ("headers", paths.headers_file),
        ("log", paths.log_file),
        ("登录配置", paths.login_paths.config_file),
        ("登录状态", paths.login_paths.state_dir),
    ]:
        table.add_row(name, Text(str(path)))
    return theme.frame(table, "路径")


def shown(key: str, value: object) -> str:
    """A setting as it may be printed: a password is shown to be set, never shown."""
    return "••••••••" if "password" in key and value else str(value)


def settings_table(settings: dict[str, object]) -> RenderableType:
    table = theme.table("设置", "值")
    for key, value in settings.items():
        table.add_row(key, Text(shown(key, value), style=theme.STYLE_NUMBER))
    return theme.frame(table, "设置")


def courses_table(courses: list[tuple[int, str, str]]) -> Panel:
    """(position, name, semester) rows; the semester is the title unless mixed."""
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


def confirm_the_risk(console: Console, *, assume_yes: bool) -> None:
    """Make sure somebody has accepted what a real run means, or stop."""
    if assume_yes:
        return
    console.print(Text(RISK, style=f"bold {theme.STYLE_WARNING}"))
    console.print(Text("加 --yes 可以跳过这个确认。", style=theme.STYLE_DIM))
    if not has_a_terminal():
        # A prompt with no terminal aborts at once with a bare "Aborted.".
        console.print(
            f"[{theme.STYLE_BLOCKED}]当前没有终端可以确认。[/{theme.STYLE_BLOCKED}]"
            "如果接受上面的风险，请加 --yes。"
        )
        raise typer.Exit(1)
    if not typer.confirm("我了解风险，继续吗？", default=False):
        console.print("已取消。")
        raise typer.Exit()
