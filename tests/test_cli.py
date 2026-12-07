import json
import sys
from pathlib import Path

import pytest
from ruclogin import Browser
from typer.testing import CliRunner

from rucourse import cli as cli_module
from rucourse.cli import app
from rucourse.paths import CoursePaths

COURSES = [
    {"ktmc_name": "算法", "jczy013id": "2024-2025-1"},
    {"ktmc_name": "编译", "jczy013id": "2024-2025-1"},
]


def _with_courses(tmp_path: Path) -> list[str]:
    paths = CoursePaths.create(tmp_path)
    paths.ensure()
    paths.courses_file.write_text(json.dumps(COURSES), encoding="utf-8")
    return ["--config-dir", str(tmp_path)]


def test_config_roundtrip(tmp_path: Path) -> None:
    runner = CliRunner()
    args = ["--config-dir", str(tmp_path)]
    assert (
        runner.invoke(
            app, ["config", "set", "round_interval_minutes", "10", *args]
        ).exit_code
        == 0
    )
    result = runner.invoke(app, ["config", "list", *args])
    assert result.exit_code == 0
    assert "10" in result.output


def test_doctor_refuses_a_setup_with_nothing_to_select(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["doctor", "--config-dir", str(tmp_path)])
    assert result.exit_code == 1
    assert "还不能运行" in result.output
    assert "rucourse collect" in result.output
    assert "Traceback" not in result.output


def test_bare_courses_and_config_list_as_they_do_in_the_app(tmp_path: Path) -> None:
    """The README says `rucourse courses` lists; a usage error is not a list."""
    args = _with_courses(tmp_path)
    courses = CliRunner().invoke(app, ["courses", *args])
    assert courses.exit_code == 0
    assert "算法" in courses.output
    config = CliRunner().invoke(app, ["config", *args])
    assert config.exit_code == 0
    assert "round_interval_minutes" in config.output


def test_courses_list_says_what_to_do_when_empty(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["courses", "list", "--config-dir", str(tmp_path)])
    assert result.exit_code == 0
    assert "rucourse collect" in result.output


def test_courses_remove_drops_one_entry(tmp_path: Path) -> None:
    args = _with_courses(tmp_path)
    runner = CliRunner()
    assert runner.invoke(app, ["courses", "remove", "1", *args]).exit_code == 0
    result = runner.invoke(app, ["courses", "list", *args])
    assert "算法" not in result.output
    assert "编译" in result.output


def test_courses_rejects_a_position_that_is_not_there(tmp_path: Path) -> None:
    args = _with_courses(tmp_path)
    assert CliRunner().invoke(app, ["courses", "remove", "9", *args]).exit_code != 0


def test_login_signs_in_to_this_tools_own_login_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`rucourse login` is `ruclogin login` aimed at the directory this tool
    reads from -- under --config-dir, not wherever ruclogin would go alone."""
    seen: list[object] = []

    def fake_sign_in(paths: object, **kwargs: object) -> None:
        seen.append(paths)
        seen.append(kwargs)

    monkeypatch.setattr(cli_module, "sign_in", fake_sign_in)

    result = CliRunner().invoke(
        app, ["login", "--config-dir", str(tmp_path), "--browser", "Firefox"]
    )

    assert result.exit_code == 0, result.output
    assert seen[0] == CoursePaths.create(tmp_path).login_paths
    assert seen[1] == {
        "browser": Browser.FIREFOX,
        "trace": False,
    }


def test_login_refuses_a_browser_outside_the_three(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        app, ["login", "--config-dir", str(tmp_path), "--browser", "chrome"]
    )
    assert result.exit_code == 2
    assert "webkit" in result.output


def test_the_mail_password_is_never_printed(tmp_path: Path) -> None:
    args = ["--config-dir", str(tmp_path)]
    for command in (
        ["config", "set", "smtp_password", "AUTHCODE", *args],
        ["config", "list", *args],
    ):
        result = CliRunner().invoke(app, command)
        assert result.exit_code == 0
        assert "AUTHCODE" not in result.output
    assert "AUTHCODE" in CoursePaths.create(tmp_path).config_file.read_text()


def test_notify_says_what_is_missing_before_sending(tmp_path: Path) -> None:
    args = ["--config-dir", str(tmp_path)]
    nothing = CliRunner().invoke(app, ["notify", *args])
    assert nothing.exit_code == 1
    assert "notify_email" in nothing.output
    CliRunner().invoke(app, ["config", "set", "notify_email", "me@qq.com", *args])
    half = CliRunner().invoke(app, ["notify", *args])
    assert half.exit_code == 1
    assert "smtp_host" in half.output


def test_notify_explains_a_wrong_authorisation_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import smtplib

    args = ["--config-dir", str(tmp_path)]
    for key, value in (
        ("notify_email", "me@qq.com"),
        ("smtp_host", "smtp.qq.com"),
        ("smtp_user", "me@qq.com"),
        ("smtp_password", "WRONG"),
    ):
        CliRunner().invoke(app, ["config", "set", key, value, *args])

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise smtplib.SMTPAuthenticationError(535, b"bad")

    monkeypatch.setattr(smtplib, "SMTP_SSL", refuse)
    result = CliRunner().invoke(app, ["notify", *args])
    assert result.exit_code == 1
    assert "授权码" in result.output
    assert "WRONG" not in result.output


def test_a_config_error_is_printed_as_it_is(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Pydantic's "[type=..., input_value=...]" is not markup: it was swallowed."""
    paths = CoursePaths.create(tmp_path)
    paths.ensure()
    paths.config_file.write_text(
        "[course]\nrequests_per_second = 0\n", encoding="utf-8"
    )
    monkeypatch.setattr(cli_module.console, "width", 300)
    monkeypatch.setattr(
        sys, "argv", ["rucourse", "config", "--config-dir", str(tmp_path)]
    )

    with pytest.raises(SystemExit):
        cli_module.entry_point()

    assert "[type=greater_than, input_value=0" in capsys.readouterr().out


def test_brackets_in_an_error_do_not_crash_printing_it(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli_module.console, "width", 300)

    def broken() -> None:
        msg = "课程列表格式有误（[/x]）"
        raise ValueError(msg)

    monkeypatch.setattr(cli_module, "app", broken)

    with pytest.raises(SystemExit):
        cli_module.entry_point()

    assert "课程列表格式有误（[/x]）" in capsys.readouterr().out


def test_a_config_dir_before_the_subcommand_is_the_subcommands(tmp_path: Path) -> None:
    """`courses --config-dir D remove 1` used to remove from the default list."""
    args = _with_courses(tmp_path)
    runner = CliRunner()
    assert runner.invoke(app, ["courses", *args, "remove", "1"]).exit_code == 0
    assert (
        runner.invoke(
            app, ["config", *args, "set", "round_interval_minutes", "10"]
        ).exit_code
        == 0
    )

    listed = runner.invoke(app, ["courses", "list", *args]).output
    assert "算法" not in listed
    assert "编译" in listed
    assert "round_interval_minutes = 10" in CoursePaths.create(
        tmp_path
    ).config_file.read_text(encoding="utf-8")
