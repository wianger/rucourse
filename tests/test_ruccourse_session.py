from __future__ import annotations

from typing import Any, cast

import pytest
from cookie_checks import always_invalid, always_valid, unreachable
from rich.console import Console
from ruccourse import session as session_module
from ruccourse.client import CourseClient
from ruccourse.session import SessionKeeper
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


async def test_a_failed_relogin_does_not_end_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nobody is at the keyboard at 3am; losing the whole run is the worse loss."""
    monkeypatch.setattr(session_module, "check_cookies_detailed", always_invalid)

    class RefusingSession(StubLoginSession):
        async def get_cookies(self, **kwargs: Any) -> Any:
            if not kwargs.get("cache", True):
                raise TimeoutError("nobody signed in")
            return dict(self.cookies)

    # Must not raise: the next check is seconds away.
    await _keeper(RefusingSession({"SESSION": "s"})).refresh(
        cast(CourseClient, StubClient())
    )
