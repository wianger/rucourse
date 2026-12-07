import smtplib
from pathlib import Path
from typing import Annotated

import typer
from ruclogin import Browser
from ruclogin.cli import sign_in

from .collector import collect_courses_async
from .commands import (
    EXPECTED_FAILURES,
    check_order,
    console,
    parse_clock_time,
    print_error,
    run_async,
    run_night,
)
from .courses import load_courses, remove_course
from .logging_utils import configure_logging
from .mail import Mail
from .notify import email_route, why_it_failed
from .paths import CoursePaths
from .preflight import PreFlight
from .present import (
    courses_table,
    paths_table,
    print_report,
    settings_table,
    shown,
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


# Bare `config` and `courses` list their contents rather than print usage.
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
    debug: Annotated[
        bool, typer.Option("--debug", help="在终端显示调试日志和完整报错。")
    ] = False,
    config_dir: ConfigDir = None,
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

    只在每个轮间隔（默认 5 分钟，见 round_interval_minutes）的整点前后发请求，
    每门课分到的请求一样多。
    每次启动前都会先检查：课程列表过期、没有保存学号密码等问题会拒绝启动，
    `--force` 可以强行启动。
    """
    paths = CoursePaths.create(config_dir)
    settings = load_settings(paths)
    configure_logging(paths.log_file, debug=debug, console=console)
    stop_time = parse_clock_time(until, "--until")
    start_time = parse_clock_time(start, "--from")
    check_order(start_time, stop_time)
    # --debug means the user wants the raw log stream, not a table.
    dashboard = RunDashboard(console, enabled=console.is_terminal and not debug)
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
        bool,
        typer.Option(
            "--trace",
            help="保存 Playwright 跟踪记录，用于排查问题。"
            "记录里有登录 cookie，ruclogin logout 会删除。",
        ),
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
    browser: Annotated[
        Browser | None,
        typer.Option(
            "--browser",
            case_sensitive=False,
            help="用 Playwright 下载的哪个浏览器登录，默认 chromium。会保存下来。",
        ),
    ] = None,
    trace: Annotated[
        bool, typer.Option("--trace", help="保存 Playwright 跟踪记录，用于排查问题。")
    ] = False,
    config_dir: ConfigDir = None,
) -> None:
    """登录并保存登录状态，和 `ruclogin login` 相同。"""
    # This tool's login directory (under --config-dir), not ruclogin's default.
    sign_in(
        CoursePaths.create(config_dir).login_paths,
        browser=browser,
        trace=trace,
    )


@app.command()
def doctor(
    config_dir: ConfigDir = None,
) -> None:
    """检查配置和登录，和 run 启动前的检查相同。"""
    paths = CoursePaths.create(config_dir)
    settings = load_settings(paths)
    configure_logging(paths.log_file, verbose=True, console=console)
    report = run_async(PreFlight(paths=paths, settings=settings).online())
    print_report(console, report)
    raise typer.Exit(0 if report.sound else 1)


@app.command()
def notify(
    config_dir: ConfigDir = None,
) -> None:
    """发一封测试邮件，确认通知设置能用。"""
    route = email_route(load_settings(CoursePaths.create(config_dir)))
    if route is None:
        console.print("还没有设置邮件通知：rucourse config set notify_email 你的邮箱")
        raise typer.Exit(1)
    if not route.complete:
        console.print(f"还缺 {'、'.join(route.missing)}：rucourse config set 键 值")
        raise typer.Exit(1)
    try:
        route.deliver(
            Mail(
                "测试邮件",
                body=("收到这封信，说明选课结果能发到这个邮箱。",),
                facts=(("收件", route.to), ("发件服务器", route.host)),
            )
        )
    except (OSError, smtplib.SMTPException) as exc:
        print_error(f"发往 {route.to} 失败：{why_it_failed(exc)}")
        raise typer.Exit(1) from None
    console.print(
        f"已发到 {route.to}，请查看收件箱，没看到也查一下垃圾邮件。", markup=False
    )


@app.command()
def paths(
    config_dir: ConfigDir = None,
) -> None:
    """显示配置、课程列表、请求头和日志的位置。"""
    console.print(paths_table(CoursePaths.create(config_dir)))


@config_app.callback()
def config_main(
    ctx: typer.Context,
    config_dir: ConfigDir = None,
) -> None:
    # Before the subcommand, it is the subcommand's: `config --config-dir D …`.
    ctx.obj = config_dir
    if ctx.invoked_subcommand is None:
        config_list(ctx, config_dir=config_dir)


@config_app.command("list")
def config_list(
    ctx: typer.Context,
    config_dir: ConfigDir = None,
) -> None:
    """列出全部设置和当前值。"""
    settings = load_settings(CoursePaths.create(config_dir or ctx.obj))
    console.print(settings_table(settings.model_dump()))


@config_app.command("set")
def config_set(
    ctx: typer.Context,
    key: str,
    value: str,
    config_dir: ConfigDir = None,
) -> None:
    """修改一项设置并保存。"""
    stored = set_setting(CoursePaths.create(config_dir or ctx.obj), key, value)
    console.print(f"{key} = {shown(key, stored)}", markup=False)


@courses_app.callback()
def courses_main(
    ctx: typer.Context,
    config_dir: ConfigDir = None,
) -> None:
    # Before the subcommand, it is the subcommand's: `courses --config-dir D …`.
    ctx.obj = config_dir
    if ctx.invoked_subcommand is None:
        courses_list(ctx, config_dir=config_dir)


@courses_app.command("list")
def courses_list(
    ctx: typer.Context,
    config_dir: ConfigDir = None,
) -> None:
    """列出已抓取的课程。"""
    paths = CoursePaths.create(config_dir or ctx.obj)
    entries = load_courses(paths)
    if not entries:
        console.print("还没有抓取课程，请运行 `rucourse collect`。")
        return
    console.print(
        courses_table(
            [(course.row, course.name, course.semester_label) for course in entries]
        )
    )


@courses_app.command("remove")
def courses_remove(
    ctx: typer.Context,
    position: Annotated[int, typer.Argument(help="`courses list` 里的序号。")],
    config_dir: ConfigDir = None,
) -> None:
    """从列表里删掉一门课。"""
    dropped = remove_course(CoursePaths.create(config_dir or ctx.obj), position)
    console.print(f"已删除 {dropped.name}。", markup=False)


def entry_point() -> None:
    """Run the CLI, keeping actionable failures off the traceback path.

    `run_async` covers async commands; this covers the synchronous ones.
    """
    try:
        app()
    except EXPECTED_FAILURES as exc:
        print_error(exc)
        # SystemExit, not typer.Exit: outside Click's runtime a typer.Exit
        # would escape with a traceback.
        raise SystemExit(1) from None
