from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Annotated

import typer
from ruclogin.cli import sign_in

from .collector import collect_courses_async
from .commands import (
    EXPECTED_FAILURES,
    check_order,
    console,
    parse_from,
    parse_until,
    run_async,
    run_night,
    settings_overrides,
)
from .courses import load_courses, move_course, remove_course
from .logging_utils import configure_logging
from .paths import CoursePaths
from .preflight import PreFlight, PreFlightReport
from .present import (
    REORDER_NOTE,
    courses_table,
    paths_table,
    print_report,
    settings_table,
    shown,
    step,
)
from .settings import load_settings, set_setting
from .ui import RunDashboard

ConfigDir = Annotated[
    Path | None,
    typer.Option(
        "--config-dir",
        envvar="RUCOURSE_CONFIG_DIR",
        help="使用单独的状态目录。",
    ),
]


AsJson = Annotated[
    bool, typer.Option("--json", help="输出 JSON 而不是表格，供脚本使用。")
]


def _emit_json(data: object) -> None:
    typer.echo(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def _show_version(value: bool) -> None:
    if value:
        from importlib.metadata import version

        console.print(f"rucourse {version('rucourse')}")
        raise typer.Exit()


app = typer.Typer(
    help="人大自动选课。",
    add_completion=False,
    no_args_is_help=True,
    context_settings={"help_option_names": ["-h", "--help"]},
)


@app.callback()
def main(
    _version: Annotated[
        bool,
        typer.Option("--version", callback=_show_version, is_eager=True),
    ] = False,
) -> None:
    pass


# Bare `config` and `courses` list: a person who types
# the noun wants to see the thing, not a usage error.
config_app = typer.Typer(
    help="查看和修改设置；不带子命令时列出全部设置。",
    add_completion=False,
    invoke_without_command=True,
)
app.add_typer(config_app, name="config")
courses_app = typer.Typer(
    help="查看和调整已抓取的课程；不带子命令时列出课程。",
    add_completion=False,
    invoke_without_command=True,
)
app.add_typer(courses_app, name="courses")


@app.command()
def run(
    verbose: Annotated[
        bool, typer.Option("--verbose", help="在终端显示运行日志。")
    ] = False,
    debug: Annotated[
        bool, typer.Option("--debug", help="在终端显示调试日志和完整报错。")
    ] = False,
    config_dir: ConfigDir = None,
    requests_per_second: Annotated[
        float | None,
        typer.Option("--rps", help="本次运行临时改用的每秒请求数。"),
    ] = None,
    until: Annotated[
        str | None,
        typer.Option(
            "--until",
            help="到这个时间停止（HH:MM 或 YYYY-MM-DD HH:MM）。",
        ),
    ] = None,
    start: Annotated[
        str | None,
        typer.Option(
            "--from",
            help="从这个时间之后的第一个整点轮次开始（HH:MM 或 YYYY-MM-DD HH:MM）。",
        ),
    ] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="跳过风险确认。")] = False,
    force: Annotated[
        bool,
        typer.Option("--force", help="启动前检查有致命问题时也强行启动。"),
    ] = False,
) -> None:
    """开始选课，直到每门课都有结果。

    只在每个五分钟整点前后发请求，每门课分到的请求一样多。
    每次启动前都会先检查：课程列表过期、登录失效等问题会拒绝启动，
    `--force` 可以强行启动。
    """
    paths = CoursePaths.create(config_dir)
    settings = load_settings(paths, settings_overrides(requests_per_second))
    configure_logging(paths.log_file, verbose=verbose, debug=debug, console=console)
    stop_time, start_time = parse_until(until), parse_from(start)
    check_order(start_time, stop_time)
    # --verbose/--debug mean the user wants the raw log stream, not a table.
    dashboard = RunDashboard(
        console, enabled=console.is_terminal and not (verbose or debug)
    )
    run_async(
        run_night(
            paths,
            settings,
            assume_yes=yes,
            force=force,
            dash=dashboard,
            stop_time=stop_time,
            start_time=start_time,
        )
    )


@app.command()
def collect(
    trace: Annotated[
        bool, typer.Option("--trace", help="保存 Playwright 跟踪记录，用于排查问题。")
    ] = False,
    replace: Annotated[
        bool,
        typer.Option(
            "--replace",
            help="清空原有列表重新抓取，而不是追加。",
        ),
    ] = False,
    config_dir: ConfigDir = None,
) -> None:
    """在浏览器里把想选的课各点一次，抓取选课请求。

    新抓的课追加在原有课程之后，已有的课不变。
    抓到其他学期的课时会替换整个列表，`--replace` 也会。
    """
    paths = CoursePaths.create(config_dir)
    configure_logging(paths.log_file, verbose=True, console=console)
    run_async(collect_courses_async(paths=paths, trace=trace, replace=replace))


@app.command()
def login(
    username: Annotated[
        str | None,
        typer.Option("--username", help="登录前先保存这个学号。"),
    ] = None,
    password: Annotated[
        str | None,
        typer.Option("--password", help="登录前先保存这个密码。"),
    ] = None,
    browser: Annotated[
        str | None,
        typer.Option("--browser", help="chromium（自带）、chrome 或 msedge。"),
    ] = None,
    trace: Annotated[
        bool, typer.Option("--trace", help="保存 Playwright 跟踪记录，用于排查问题。")
    ] = False,
    config_dir: ConfigDir = None,
) -> None:
    """登录并保存登录状态，和 `ruclogin login` 相同。"""
    # The login directory *this* tool reads from -- under --config-dir when
    # one is given -- not wherever `ruclogin` would put it on its own.
    sign_in(
        CoursePaths.create(config_dir).login_paths,
        username=username,
        password=password,
        browser=browser,
        trace=trace,
    )


@app.command()
def setup(
    config_dir: ConfigDir = None,
) -> None:
    """第一次使用：依次登录、抓取课程、检查配置，哪一步失败就停在哪一步。"""
    paths = CoursePaths.create(config_dir)
    configure_logging(paths.log_file, verbose=True, console=console)
    step(console, 1, 3, "登录。")
    sign_in(paths.login_paths)
    step(console, 2, 3, "抓取想选的课。")
    captured = run_async(collect_courses_async(paths=paths))
    if not captured:
        console.print(
            "[red]没有抓到课程。[/red]请运行 `rucourse collect`，把想选的课各点一次，"
            "再运行 `rucourse doctor`。"
        )
        raise typer.Exit(1)
    step(console, 3, 3, "检查配置。")
    report = PreFlight(paths=paths, settings=load_settings(paths)).offline()
    print_report(console, report)
    if not report.sound:
        raise typer.Exit(1)
    console.print("\n[bold]下一步：[/bold]`uv run rucourse run`")


@app.command()
def check(
    config_dir: ConfigDir = None,
    as_json: AsJson = False,
) -> None:
    """联网检查：除了 `doctor` 的内容，还会问教务系统登录状态是否有效。

    正式运行前建议跑一次。
    """
    paths = CoursePaths.create(config_dir)
    settings = load_settings(paths)
    configure_logging(paths.log_file, verbose=not as_json, console=console)
    report = run_async(PreFlight(paths=paths, settings=settings).online())
    _report(report, as_json=as_json)


@app.command()
def paths(
    config_dir: ConfigDir = None,
) -> None:
    """显示配置、课程列表、请求头和日志的位置。"""
    console.print(paths_table(CoursePaths.create(config_dir)))


@app.command()
def doctor(
    config_dir: ConfigDir = None,
    as_json: AsJson = False,
) -> None:
    """离线检查配置还缺什么，不联网。登录状态是否有效用 `check` 检查。"""
    paths = CoursePaths.create(config_dir)
    settings = load_settings(paths)
    report = PreFlight(paths=paths, settings=settings).offline()
    if as_json:
        _report(report, as_json=True)
    print_report(console, report)
    console.print("[dim]`rucourse check` 会联网检查登录状态。[/dim]")
    if not report.sound:
        raise typer.Exit(1)


@config_app.callback()
def config_main(
    ctx: typer.Context,
    config_dir: ConfigDir = None,
    as_json: AsJson = False,
) -> None:
    if ctx.invoked_subcommand is None:
        config_list(config_dir=config_dir, as_json=as_json)


@config_app.command("list")
def config_list(
    config_dir: ConfigDir = None,
    as_json: AsJson = False,
) -> None:
    """列出全部设置和当前值。"""
    settings = load_settings(CoursePaths.create(config_dir))
    if as_json:
        data = settings.model_dump()
        data["smtp_password"] = shown("smtp_password", data["smtp_password"])
        _emit_json(data)
        return
    console.print(settings_table(settings.model_dump()))


@config_app.command("get")
def config_get(
    key: str,
    config_dir: ConfigDir = None,
) -> None:
    """显示一项设置。"""
    settings = load_settings(CoursePaths.create(config_dir))
    data = settings.model_dump()
    if key not in data:
        raise typer.BadParameter(f"没有这项设置：{key}")
    console.print(shown(key, data[key]))


@config_app.command("set")
def config_set(
    key: str,
    value: str,
    config_dir: ConfigDir = None,
) -> None:
    """修改一项设置并保存。"""
    stored = set_setting(CoursePaths.create(config_dir), key, value)
    console.print(f"{key} = {shown(key, stored)}")


@courses_app.callback()
def courses_main(
    ctx: typer.Context,
    config_dir: ConfigDir = None,
    as_json: AsJson = False,
) -> None:
    if ctx.invoked_subcommand is None:
        courses_list(config_dir=config_dir, as_json=as_json)


@courses_app.command("list")
def courses_list(
    config_dir: ConfigDir = None,
    as_json: AsJson = False,
) -> None:
    """列出已抓取的课程。"""
    paths = CoursePaths.create(config_dir)
    entries = load_courses(paths)
    if as_json:
        _emit_json(
            [
                {"position": c.row, "name": c.name, "semester": c.semester_code}
                for c in entries
            ]
        )
        return
    if not entries:
        console.print("还没有抓取课程，请运行 `rucourse collect`。")
        return
    console.print(
        courses_table(
            [(course.row, course.name, course.semester_label) for course in entries]
        )
    )
    console.print(REORDER_NOTE)


@courses_app.command("remove")
def courses_remove(
    position: Annotated[int, typer.Argument(help="`courses list` 里的序号。")],
    config_dir: ConfigDir = None,
) -> None:
    """从列表里删掉一门课。"""
    dropped = remove_course(CoursePaths.create(config_dir), position)
    console.print(f"已删除 {dropped.name}。")


@courses_app.command("move")
def courses_move(
    position: Annotated[int, typer.Argument(help="`courses list` 里的序号。")],
    to: Annotated[int, typer.Argument(help="新的序号。")],
    config_dir: ConfigDir = None,
) -> None:
    """调整课程顺序。"""
    moved = move_course(CoursePaths.create(config_dir), position, to)
    console.print(f"已把 {moved.name} 移到第 {to} 位。")


def _report(report: PreFlightReport, *, as_json: bool) -> None:
    """A pre-flight, printed, with the exit code its verdict deserves."""
    if as_json:
        _emit_json(
            {
                "sound": report.sound,
                "findings": [asdict(finding) for finding in report.findings],
            }
        )
    else:
        print_report(console, report)
    raise typer.Exit(0 if report.sound else 1)


def entry_point() -> None:
    """Run the CLI, keeping actionable failures off the traceback path.

    `_run_async` covers the commands that await something; this covers the
    ones that do their work synchronously, where a bad config file would
    otherwise arrive as a wall of red frames.
    """
    try:
        app()
    except EXPECTED_FAILURES as exc:
        console.print(f"[red]{exc}[/red]")
        # SystemExit, not typer.Exit: this is outside Click's runtime, which is
        # what turns a typer.Exit into an exit code. Raised here it simply
        # escapes, and the traceback it prints is the exact thing this function
        # exists to prevent.
        raise SystemExit(1) from None
