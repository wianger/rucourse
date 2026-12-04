import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from rucourse import cli as cli_module
from rucourse.cli import app
from rucourse.commands import check_order, parse_from, parse_until
from rucourse.paths import CoursePaths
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
    assert "rucourse collect" in result.output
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
    # The record is the one thing a rehearsal leaves behind, and it is kept
    # apart from real Rounds; `tune` reads it, and says what it is.
    paths = CoursePaths.create(tmp_path)
    assert list(paths.rehearsals_dir.glob("*.jsonl"))
    assert not list(paths.runs_dir.glob("*.jsonl"))
    tuned = CliRunner().invoke(app, ["tune", "--config-dir", str(tmp_path)])
    assert tuned.exit_code == 0
    assert "From rehearsals, not real Rounds" in tuned.output


def test_courses_list_shows_the_order_requests_will_follow(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["courses", "list", *_with_courses(tmp_path)])
    assert result.exit_code == 0
    assert result.output.index("算法") < result.output.index("编译")


def test_bare_courses_and_config_list_as_they_do_in_the_app(tmp_path: Path) -> None:
    """The README says `rucourse courses` lists; a usage error is not a list."""
    args = _with_courses(tmp_path)
    courses = CliRunner().invoke(app, ["courses", *args])
    assert courses.exit_code == 0
    assert "算法" in courses.output
    config = CliRunner().invoke(app, ["config", "--json", *args])
    assert config.exit_code == 0
    assert '"round_interval_minutes"' in config.output


def test_courses_list_says_what_to_do_when_empty(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["courses", "list", "--config-dir", str(tmp_path)])
    assert result.exit_code == 0
    assert "rucourse collect" in result.output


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
    assert parse_until("2027-01-02 08:30") == datetime(2027, 1, 2, 8, 30)
    soon = parse_until("23:59")
    assert soon is not None
    assert soon > datetime.now()
    # A time that has already passed today means the coming one.
    assert soon - datetime.now() < timedelta(days=1)


def test_until_refuses_a_date_already_past() -> None:
    """A run that stops the moment it starts is a mistyped date, not a wish."""
    with pytest.raises(Exception, match="already past"):
        parse_until("2020-01-01 06:00")


def test_until_rejects_nonsense() -> None:
    with pytest.raises(Exception, match="HH:MM"):
        parse_until("half past nine")


def test_from_reads_like_until_and_must_come_first() -> None:
    """A Start time is on the same clock and in the same forms as a Stop
    time; one after the other is a night of nothing."""
    assert parse_from("2027-01-02 08:30") == datetime(2027, 1, 2, 8, 30)
    with pytest.raises(Exception, match=r"--from .* already past"):
        parse_from("2020-01-01 06:00")
    check_order(datetime(2027, 1, 2, 8, 30), datetime(2027, 1, 2, 12, 0))
    with pytest.raises(Exception, match="not before"):
        check_order(datetime(2027, 1, 2, 12, 0), datetime(2027, 1, 2, 8, 30))


def test_run_refuses_burst_together_with_from(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        app,
        [
            "run",
            "--simulate",
            "--burst",
            "--from",
            "2027-01-02 08:30",
            *_with_courses(tmp_path),
        ],
    )
    assert result.exit_code != 0
    assert "Pick one" in result.output


def test_an_actionable_failure_exits_cleanly_rather_than_raising(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`entry_point` sits outside Click's runtime, which is what turns a
    `typer.Exit` into an exit code. Raised there it simply escaped, and printed
    the traceback the function exists to prevent."""
    monkeypatch.setattr(
        sys, "argv", ["rucourse", "check", "--config-dir", str(tmp_path)]
    )

    with pytest.raises(SystemExit) as caught:
        cli_module.entry_point()

    assert caught.value.code == 1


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
        app, ["login", "--config-dir", str(tmp_path), "--browser", "chrome"]
    )

    assert result.exit_code == 0, result.output
    assert seen[0] == CoursePaths.create(tmp_path).login_paths
    assert seen[1] == {
        "username": None,
        "password": None,
        "browser": "chrome",
        "allow_plaintext_password": False,
        "trace": False,
    }


def test_setup_runs_the_first_run_in_order_and_says_what_is_next(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    steps: list[str] = []

    def fake_sign_in(_paths: object, **_kwargs: object) -> None:
        steps.append("login")

    async def fake_collect(
        *, paths: CoursePaths, trace: bool = False
    ) -> list[dict[str, str]]:
        del trace
        steps.append("collect")
        paths.ensure()
        paths.courses_file.write_text(json.dumps(COURSES), encoding="utf-8")
        return COURSES

    monkeypatch.setattr(cli_module, "sign_in", fake_sign_in)
    monkeypatch.setattr(cli_module, "collect_courses_async", fake_collect)

    result = CliRunner().invoke(app, ["setup", "--config-dir", str(tmp_path)])

    assert steps == ["login", "collect"]
    # No session is saved in the temporary directory, so the offline check
    # cannot be sound -- and setup says so rather than pretending.
    assert result.exit_code == 1, result.output
    assert "Step 3 of 3" in result.output


def test_setup_stops_when_nothing_was_captured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    steps: list[str] = []

    def fake_sign_in(_paths: object, **_kwargs: object) -> None:
        steps.append("login")

    async def fake_collect(
        *, paths: CoursePaths, trace: bool = False
    ) -> list[dict[str, str]]:
        del paths, trace
        steps.append("collect")
        return []

    monkeypatch.setattr(cli_module, "sign_in", fake_sign_in)
    monkeypatch.setattr(cli_module, "collect_courses_async", fake_collect)

    result = CliRunner().invoke(app, ["setup", "--config-dir", str(tmp_path)])

    assert result.exit_code == 1
    assert "No courses captured" in result.output
    assert "Step 3" not in result.output


def test_json_output_for_scripts(tmp_path: Path) -> None:
    import json

    paths = CoursePaths.create(tmp_path)
    paths.ensure()
    paths.courses_file.write_text(
        json.dumps([{"ktmc_name": "算法", "jczy013id": "2026-2027-1"}]),
        encoding="utf-8",
    )
    base = ["--config-dir", str(tmp_path)]
    courses = CliRunner().invoke(app, ["courses", "list", "--json", *base])
    assert json.loads(courses.output) == [
        {"position": 1, "name": "算法", "semester": "2026-2027-1"}
    ]
    settings = CliRunner().invoke(app, ["config", "list", "--json", *base])
    assert json.loads(settings.output)["round_interval_minutes"] == 5
    doctor = CliRunner().invoke(app, ["doctor", "--json", *base])
    report = json.loads(doctor.output)
    assert report["sound"] is False
    assert doctor.exit_code == 1
    assert any(f["name"] == "saved session" and not f["ok"] for f in report["findings"])


def test_the_mail_password_is_never_printed(tmp_path: Path) -> None:
    args = ["--config-dir", str(tmp_path)]
    for command in (
        ["config", "set", "smtp_password", "AUTHCODE", *args],
        ["config", "get", "smtp_password", *args],
        ["config", "list", *args],
        ["config", "list", "--json", *args],
    ):
        result = CliRunner().invoke(app, command)
        assert result.exit_code == 0
        assert "AUTHCODE" not in result.output
    assert "AUTHCODE" in CoursePaths.create(tmp_path).config_file.read_text()
