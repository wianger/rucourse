"""Parsing the run's times, and the risk prompt."""

from datetime import datetime, timedelta
from io import StringIO

import pytest
import typer
from rich.console import Console
from ruclogin import WrongPasswordError

from rucourse import commands as commands_module
from rucourse.commands import check_order, parse_clock_time, print_error, run_async
from rucourse.present import confirm_the_risk

# A full date the tests can rely on being ahead, whenever they run.
NEXT_YEAR = datetime.now().year + 1


def test_until_accepts_a_bare_time_and_a_full_timestamp() -> None:
    assert parse_clock_time(f"{NEXT_YEAR}-01-02 08:30", "--until") == datetime(
        NEXT_YEAR, 1, 2, 8, 30
    )
    # Midnight has passed today, so it means the coming one: tomorrow's.
    midnight = parse_clock_time("00:00", "--until")
    assert midnight is not None
    assert midnight.date() == (datetime.now() + timedelta(days=1)).date()


def test_until_refuses_a_date_already_past() -> None:
    """A run that stops the moment it starts is a mistyped date, not a wish."""
    with pytest.raises(Exception, match="已经过了"):
        parse_clock_time("2020-01-01 06:00", "--until")


def test_until_rejects_nonsense() -> None:
    with pytest.raises(Exception, match="HH:MM"):
        parse_clock_time("half past nine", "--until")


def test_from_reads_like_until_and_must_come_first() -> None:
    """A Start time is on the same clock and in the same forms as a Stop
    time; one after the other is a night of nothing."""
    assert parse_clock_time(f"{NEXT_YEAR}-01-02 08:30", "--from") == datetime(
        NEXT_YEAR, 1, 2, 8, 30
    )
    with pytest.raises(Exception, match=r"--from .* 已经过了"):
        parse_clock_time("2020-01-01 06:00", "--from")
    check_order(datetime(2027, 1, 2, 8, 30), datetime(2027, 1, 2, 12, 0))
    with pytest.raises(Exception, match="不早于"):
        check_order(datetime(2027, 1, 2, 12, 0), datetime(2027, 1, 2, 8, 30))


@pytest.mark.parametrize(("answer", "code"), [("n\n", 0), ("\n", 0), ("", 1)])
def test_declining_the_risk_is_not_a_failure(
    monkeypatch: pytest.MonkeyPatch, answer: str, code: int
) -> None:
    """Saying no, or just Enter, exits 0; Ctrl+D is a cancel, exit 1."""
    monkeypatch.setattr("rucourse.present.has_a_terminal", lambda: True)

    async def ask() -> None:
        confirm_the_risk(Console(file=StringIO()), assume_yes=False)

    monkeypatch.setattr("sys.stdin", StringIO(answer))
    with pytest.raises(typer.Exit) as caught:
        run_async(ask())
    assert caught.value.exit_code == code


def test_a_wrong_password_is_answered_with_this_tools_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ruclogin's own command would save the password where --config-dir does
    not look; `rucourse login` saves it here."""
    out = StringIO()
    monkeypatch.setattr(commands_module, "console", Console(file=out, width=200))
    print_error(WrongPasswordError())
    assert "rucourse login" in out.getvalue()
    assert "ruclogin" not in out.getvalue()
