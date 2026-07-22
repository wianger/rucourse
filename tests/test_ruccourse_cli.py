from pathlib import Path

from ruccourse.cli import app
from typer.testing import CliRunner


def test_paths_command(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["paths", "--config-dir", str(tmp_path)])
    assert result.exit_code == 0
    assert "courses" in result.output


def test_config_roundtrip(tmp_path: Path) -> None:
    runner = CliRunner()
    args = ["--config-dir", str(tmp_path)]
    assert runner.invoke(app, ["config", "set", "gap", "10", *args]).exit_code == 0
    result = runner.invoke(app, ["config", "get", "gap", *args])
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
    assert "Course list is empty" in result.output
    assert "Traceback" not in result.output
