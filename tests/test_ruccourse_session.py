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


async def test_a_sign_in_that_cannot_fit_waits_for_the_next_gap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Starting one with seconds left would run straight through the window.

    Stopping instead would cost the whole night to save one round, and a wait
    always begins with room -- so this defers, and the round in between runs
    with a dead session and wins nothing. That is the price.
    """
    monkeypatch.setattr(session_module, "check_cookies_detailed", always_invalid)
    login = StubLoginSession({"SESSION": "s"})

    await _keeper(login).refresh(
        cast(CourseClient, StubClient()), may_reauthenticate=False
    )

    assert login.forced_relogin is False


async def test_deferring_forever_is_still_a_lost_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The guard against the failure all of this was written to prevent.

    A run that could never fit a sign-in would otherwise defer quietly until
    morning, which is exactly the silent night this replaced.
    """
    monkeypatch.setattr(session_module, "check_cookies_detailed", always_invalid)
    keeper = _keeper(StubLoginSession({"SESSION": "s"}))
    client = cast(CourseClient, StubClient())

    async def defer_until_it_gives_up() -> None:
        for _ in range(session_module.MAX_DEFERRALS + 1):
            await keeper.refresh(client, may_reauthenticate=False)

    with pytest.raises(SessionLostError, match="never room"):
        await defer_until_it_gives_up()
