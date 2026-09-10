import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from ruccourse import cli as cli_module
from ruccourse.cli import _parse_until, app  # pyright: ignore[reportPrivateUsage]
from ruccourse.paths import CoursePaths
from typer.testing import CliRunner

COURSES = [
    {"ktmc_name": "算法", "jczy013id": "2024-2025-1"},
    {"ktmc_name": "编译", "jczy013id": "2024-2025-1"},
]


def _with_courses(tmp_path: Path) -> list[str]:
    paths = CoursePaths.create(tmp_path)
    paths.ensure()
    paths.courses_file.write_text(json.dumps(COURSES), encoding="utf-8")
    return ["--config-dir", str(tmp_path)]


def test_paths_command(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["paths", "--config-dir", str(tmp_path)])
    assert result.exit_code == 0
    assert "courses" in result.output


def test_config_roundtrip(tmp_path: Path) -> None:
    runner = CliRunner()
    args = ["--config-dir", str(tmp_path)]
    assert (
        runner.invoke(
            app, ["config", "set", "round_interval_minutes", "10", *args]
        ).exit_code
        == 0
    )
    result = runner.invoke(app, ["config", "get", "round_interval_minutes", *args])
    assert result.exit_code == 0
    assert "10" in result.output


def test_config_rejects_unknown_key(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        app, ["config", "get", "nope", "--config-dir", str(tmp_path)]
    )
    assert result.exit_code != 0


def test_check_reports_missing_courses_without_a_traceback(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["check", "--config-dir", str(tmp_path)])
    assert result.exit_code == 1
    assert "Not ready" in result.output
    assert "ruccourse collect" in result.output
    assert "Traceback" not in result.output


def test_doctor_refuses_a_setup_that_would_waste_the_night(tmp_path: Path) -> None:
    """It used to report a missing course list and exit zero regardless."""
    result = CliRunner().invoke(app, ["doctor", "--config-dir", str(tmp_path)])
    assert result.exit_code == 1
    assert "Not ready" in result.output


def test_simulate_rehearses_a_night_without_a_captured_course(
    tmp_path: Path,
) -> None:
    """A stranger's first useful command: it needs nothing to have worked yet."""
    result = CliRunner().invoke(
        app,
        ["run", "--simulate", "--config-dir", str(tmp_path), "--until", "23:59"],
    )
    assert result.exit_code == 0
    assert "fake academic system" in result.output
    # The same per-course breakdown a real run logs, so a rehearsal reads the
    # way the morning will.
    assert "What came back" in result.output
    assert "no seats" in result.output


def test_courses_list_shows_the_order_requests_will_follow(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["courses", "list", *_with_courses(tmp_path)])
    assert result.exit_code == 0
    assert result.output.index("算法") < result.output.index("编译")


def test_courses_list_says_what_to_do_when_empty(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["courses", "list", "--config-dir", str(tmp_path)])
    assert result.exit_code == 0
    assert "ruccourse collect" in result.output


def test_courses_move_changes_the_preference_order(tmp_path: Path) -> None:
    args = _with_courses(tmp_path)
    runner = CliRunner()
    assert runner.invoke(app, ["courses", "move", "2", "1", *args]).exit_code == 0
    result = runner.invoke(app, ["courses", "list", *args])
    assert result.output.index("编译") < result.output.index("算法")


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


def test_until_accepts_a_bare_time_and_a_full_timestamp() -> None:
    assert _parse_until("2027-01-02 08:30") == datetime(2027, 1, 2, 8, 30)
    soon = _parse_until("23:59")
    assert soon is not None
    assert soon > datetime.now()
    # A time that has already passed today means the coming one.
    assert soon - datetime.now() < timedelta(days=1)


def test_until_rejects_nonsense() -> None:
    with pytest.raises(Exception, match="HH:MM"):
        _parse_until("half past nine")


def test_an_actionable_failure_exits_cleanly_rather_than_raising(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`entry_point` sits outside Click's runtime, which is what turns a
    `typer.Exit` into an exit code. Raised there it simply escaped, and printed
    the traceback the function exists to prevent."""
    monkeypatch.setattr(
        sys, "argv", ["ruccourse", "check", "--config-dir", str(tmp_path)]
    )

    with pytest.raises(SystemExit) as caught:
        cli_module.entry_point()

    assert caught.value.code == 1
