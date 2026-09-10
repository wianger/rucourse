from __future__ import annotations

from pathlib import Path

import pytest
from ruclogin import cli as cli_module
from ruclogin.auth import CookieCheck, SessionState
from ruclogin.cli import app
from ruclogin.paths import LoginPaths
from ruclogin.settings import load_settings
from typer.testing import CliRunner


def _args(tmp_path: Path) -> list[str]:
    return ["--config-dir", str(tmp_path)]


def test_paths_command_lists_every_file_it_owns(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["paths", *_args(tmp_path)])
    assert result.exit_code == 0
    for expected in ["jw cookies", "jw storage_state", "jw profile"]:
        assert expected in result.output


def test_migrate_writes_a_config_once(tmp_path: Path) -> None:
    runner = CliRunner()
    first = runner.invoke(app, ["migrate", *_args(tmp_path)])
    second = runner.invoke(app, ["migrate", *_args(tmp_path)])
    assert first.exit_code == 0
    assert "Config written" in first.output
    assert "already exists" in second.output


def test_check_without_a_session_exits_nonzero(tmp_path: Path) -> None:
    """It must say what to do, not open a browser to fix it by itself."""
    result = CliRunner().invoke(app, ["check", *_args(tmp_path)])
    assert result.exit_code == 1
    assert "ruclogin login" in result.output


def test_check_reports_the_signed_in_user(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = LoginPaths.create(tmp_path)
    paths.ensure()
    paths.cookie_cache_path("jw").write_text(
        '{"SESSION": "s", "token": "t"}', encoding="utf-8"
    )

    async def signed_in(*_args: object, **_kwargs: object) -> CookieCheck:
        return CookieCheck(state=SessionState.VALID, message="Signed in as somebody")

    monkeypatch.setattr(cli_module, "check_cookies_detailed", signed_in)
    result = CliRunner().invoke(app, ["check", *_args(tmp_path)])

    assert result.exit_code == 0
    assert "Signed in as somebody" in result.output


def test_reset_clears_the_saved_session(tmp_path: Path) -> None:
    paths = LoginPaths.create(tmp_path)
    paths.ensure()
    cookies = paths.cookie_cache_path("jw")
    cookies.write_text('{"SESSION": "s", "token": "t"}', encoding="utf-8")

    result = CliRunner().invoke(app, ["reset", *_args(tmp_path)])

    assert result.exit_code == 0
    assert not cookies.exists()


def test_login_saves_the_browser_choice_before_signing_in(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_login(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(cli_module, "_login", no_login)
    result = CliRunner().invoke(app, ["login", "--browser", "edge", *_args(tmp_path)])

    assert result.exit_code == 0
    assert load_settings(LoginPaths.create(tmp_path)).browser == "msedge"


def test_login_rejects_an_unknown_browser(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        app, ["login", "--browser", "netscape", *_args(tmp_path)]
    )
    assert result.exit_code != 0


def test_credentials_says_why_it_cannot_ask_without_a_terminal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A prompt with no terminal reaches EOF at once and aborts in one word.

    The same shape of bug as `ruccourse collect` waiting on Enter: the fix is
    to say which of the two ways forward the user has, not to abort.
    """
    monkeypatch.delenv("RUCLOGIN_USERNAME", raising=False)
    monkeypatch.delenv("RUCLOGIN_PASSWORD", raising=False)

    result = CliRunner().invoke(
        app, ["credentials", "--config-dir", str(tmp_path)], input=""
    )

    assert result.exit_code == 1
    assert "No terminal" in result.output
    assert "RUCLOGIN_PASSWORD" in result.output


def test_credentials_can_be_set_from_the_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RUCLOGIN_USERNAME", "2021201212")
    monkeypatch.setenv("RUCLOGIN_PASSWORD", "hunter2")
    stored: dict[str, str] = {}
    monkeypatch.setattr(
        cli_module,
        "update_username_and_password",
        lambda name, password, **_kwargs: stored.update(
            username=name, password=password
        ),
    )

    result = CliRunner().invoke(app, ["credentials", "--config-dir", str(tmp_path)])

    assert result.exit_code == 0
    assert stored == {"username": "2021201212", "password": "hunter2"}
    # The password itself must not be echoed back at anyone.
    assert "hunter2" not in result.output
