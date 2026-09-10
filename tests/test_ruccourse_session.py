from __future__ import annotations

from typing import Any, cast

import pytest
from cookie_checks import always_invalid, always_valid, unreachable
from rich.console import Console
from ruccourse import session as session_module
from ruccourse.client import CourseClient
from ruccourse.session import SessionKeeper, SessionLostError
from ruccourse.settings import CourseSettings
from ruccourse.ui import RunDashboard
from test_ruccourse_runner import (  # type: ignore[import-untyped]
    StubClient,
    StubLoginSession,
)


def _keeper(login_session: StubLoginSession) -> SessionKeeper:
    return SessionKeeper(
        login_session=cast(Any, login_session),
        settings=CourseSettings(),
        dashboard=RunDashboard(Console(), enabled=False),
    )


async def test_refresh_cookies_reaches_the_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = StubLoginSession({"SESSION": "fresh", "token": "fresh"})
    monkeypatch.setattr(session_module, "check_cookies_detailed", always_valid)
    client = StubClient()

    await _keeper(session).refresh(cast(CourseClient, client))

    assert client.cookies == {"SESSION": "fresh", "token": "fresh"}
    assert session.forced_relogin is False


async def test_refresh_cookies_relogins_when_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = StubLoginSession({"SESSION": "fresh", "token": "fresh"})
    monkeypatch.setattr(session_module, "check_cookies_detailed", always_invalid)
    client = StubClient()

    await _keeper(session).refresh(cast(CourseClient, client))

    assert session.forced_relogin is True
    # Nobody is at the keyboard mid-run, so waiting for one is five minutes of
    # not sending requests followed by the same failure.
    assert session.waited_for_a_human is False
    assert client.cookies == {"SESSION": "fresh", "token": "fresh"}


async def test_refresh_cookies_keeps_the_session_when_the_check_times_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A check that never answered says nothing about the session.

    Treating it as an expiry pops a browser open in the middle of a run and
    stalls the round that was about to start.
    """
    session = StubLoginSession({"SESSION": "fresh", "token": "fresh"})
    monkeypatch.setattr(session_module, "check_cookies_detailed", unreachable)
    client = StubClient()

    await _keeper(session).refresh(cast(CourseClient, client))

    assert session.forced_relogin is False
    assert client.cookies == {"SESSION": "fresh", "token": "fresh"}


async def test_a_failed_relogin_ends_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It used to carry on, on the grounds that losing the run was the worse loss.

    Measured, that reasoning was backwards. With the session dead halfway
    through a two-hour night and nobody at the keyboard, carrying on did not
    preserve the run: eighteen of the eighteen remaining rounds sent nothing,
    while it retried the sign-in every ten seconds and looked healthy. A run
    that cannot win anything is worth less than one that says so.
    """
    monkeypatch.setattr(session_module, "check_cookies_detailed", always_invalid)

    class RefusingSession(StubLoginSession):
        async def interactive_login(self, *_args: Any, **_kwargs: Any) -> Any:
            msg = "nobody signed in"
            raise TimeoutError(msg)

    with pytest.raises(SessionLostError, match="ruclogin login"):
        await _keeper(RefusingSession({"SESSION": "s"})).refresh(
            cast(CourseClient, StubClient())
        )


async def test_a_sign_in_is_not_attempted_when_it_cannot_fit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Signing in needs a person and blocks for as long as they take.

    That is longer than a whole round, so it is not something to start with
    seconds left before the window -- it would run straight through it.
    """
    monkeypatch.setattr(session_module, "check_cookies_detailed", always_invalid)
    login = StubLoginSession({"SESSION": "s"})

    with pytest.raises(SessionLostError, match="no room"):
        await _keeper(login).refresh(
            cast(CourseClient, StubClient()), may_reauthenticate=False
        )

    assert login.forced_relogin is False
