from typing import Any, cast

import pytest
from cookie_checks import always_invalid, always_valid, unreachable
from driving import StubClient
from rich.console import Console

from rucourse import session as session_module
from rucourse.client import CourseClient
from rucourse.mail import Mail
from rucourse.session import SessionKeeper, SessionLostError
from rucourse.ui import RunDashboard


class StubLoginSession:
    def __init__(self, cookies: dict[str, str]) -> None:
        self.cookies = cookies
        self.forced_relogin = False
        self.waited_for_a_human: bool | None = None
        self.rejected: Any = None

    async def saved_session(self, _domain: str = "v") -> Any:
        return dict(self.cookies) or None

    async def interactive_login(
        self, *, wait_for_human: bool = True, rejected: Any = None, **_kwargs: Any
    ) -> Any:
        self.forced_relogin = True
        self.rejected = rejected
        self.waited_for_a_human = wait_for_human
        return dict(self.cookies)


def _keeper(login_session: StubLoginSession) -> SessionKeeper:
    return SessionKeeper(
        login_session=cast(Any, login_session),
        dashboard=RunDashboard(Console(), enabled=False),
        rounds=lambda: 0,
        notify=lambda _mail: None,
    )


async def test_a_check_hands_the_cookies_to_the_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = StubLoginSession({"SESSION": "fresh", "token": "fresh"})
    monkeypatch.setattr(session_module, "check_cookies_detailed", always_valid)
    client = StubClient()

    await _keeper(session).check(cast(CourseClient, client))

    assert client.cookies == {"SESSION": "fresh", "token": "fresh"}
    assert session.forced_relogin is False


async def test_a_check_that_finds_the_session_expired_signs_in_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = StubLoginSession({"SESSION": "fresh", "token": "fresh"})
    monkeypatch.setattr(session_module, "check_cookies_detailed", always_invalid)
    client = StubClient()

    await _keeper(session).check(cast(CourseClient, client))

    assert session.forced_relogin is True
    # Nobody is at the keyboard mid-run, so waiting for one is five minutes of
    # not sending requests followed by the same failure.
    assert session.waited_for_a_human is False
    assert client.cookies == {"SESSION": "fresh", "token": "fresh"}


async def test_a_check_that_times_out_keeps_the_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A check that never answered says nothing about the session.

    Treating it as an expiry pops a browser open in the middle of a run and
    stalls the round that was about to start.
    """
    session = StubLoginSession({"SESSION": "fresh", "token": "fresh"})
    monkeypatch.setattr(session_module, "check_cookies_detailed", unreachable)
    client = StubClient()

    await _keeper(session).check(cast(CourseClient, client))

    assert session.forced_relogin is False
    assert client.cookies == {"SESSION": "fresh", "token": "fresh"}


async def test_a_failed_relogin_is_tried_again_later_not_the_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Seats are released only at fixed times; a run that stopped on one
    failed sign-in would miss every one left in the night."""
    monkeypatch.setattr(session_module, "check_cookies_detailed", always_invalid)
    told: list[Mail] = []
    tries: list[object] = []

    class FlakySession(StubLoginSession):
        async def interactive_login(self, *_args: Any, **_kwargs: Any) -> Any:
            tries.append(None)
            if len(tries) < 3:
                msg = "登录页面打不开"
                raise TimeoutError(msg)
            return {"SESSION": "fresh", "token": "fresh"}

    rounds = 1
    keeper = SessionKeeper(
        login_session=cast(Any, FlakySession({"SESSION": "s"})),
        dashboard=RunDashboard(Console(), enabled=False),
        rounds=lambda: rounds,
        notify=told.append,
    )
    client = StubClient()

    await keeper.check(cast(CourseClient, client))  # fails, says so
    # The same Interlude: after the Round, then its check. Tried once.
    await keeper.renew(cast(CourseClient, client))
    await keeper.check(cast(CourseClient, client))
    assert len(tries) == 1
    rounds = 2  # the next Interlude, however many minutes on
    await keeper.check(cast(CourseClient, client))  # fails again, quietly
    rounds = 3
    await keeper.check(cast(CourseClient, client))  # works

    assert len(tries) == 3
    assert client.cookies == {"SESSION": "fresh", "token": "fresh"}
    # One email for the outage and one for the recovery, not one per try.
    assert len(told) == 2
    assert told[0].title == "重新登录没有成功"
    assert "下次空闲时会再试" in told[0].body[0]
    assert told[1].title == "重新登录成功"


@pytest.mark.parametrize("refusal", ["wrong", "locked"])
async def test_a_refused_relogin_ends_the_run(
    refusal: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Retrying a wrong password, or into a lock, only makes it worse."""
    from ruclogin import AccountLockedError, WrongPasswordError

    monkeypatch.setattr(session_module, "check_cookies_detailed", always_invalid)

    class RefusingSession(StubLoginSession):
        async def interactive_login(self, *_args: Any, **_kwargs: Any) -> Any:
            raise WrongPasswordError if refusal == "wrong" else AccountLockedError

    with pytest.raises(SessionLostError, match="rucourse login") as caught:
        await _keeper(RefusingSession({"SESSION": "s"})).check(
            cast(CourseClient, StubClient())
        )
    # One piece of advice, for this tool's own login directory.
    assert "ruclogin" not in str(caught.value)


async def test_a_forgotten_password_is_said_to_be_cleared(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ruclogin import WrongPasswordError

    monkeypatch.setattr(session_module, "check_cookies_detailed", always_invalid)

    class Forgetting(StubLoginSession):
        async def interactive_login(self, *_args: Any, **_kwargs: Any) -> Any:
            raise WrongPasswordError(forgotten=True)

    with pytest.raises(SessionLostError, match="保存的密码已清除"):
        await _keeper(Forgetting({"SESSION": "s"})).check(
            cast(CourseClient, StubClient())
        )


async def test_missing_credentials_point_at_this_tools_login(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Not `ruclogin credentials`, which under --config-dir saves elsewhere."""
    from ruclogin import MissingCredentialsError

    monkeypatch.setattr(session_module, "check_cookies_detailed", always_invalid)

    class NoCredentials(StubLoginSession):
        async def interactive_login(self, *_args: Any, **_kwargs: Any) -> Any:
            raise MissingCredentialsError

    with pytest.raises(SessionLostError, match="rucourse login") as caught:
        await _keeper(NoCredentials({"SESSION": "s"})).check(
            cast(CourseClient, StubClient())
        )
    assert "ruclogin credentials" not in str(caught.value)


async def test_a_sign_in_is_told_which_session_was_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """So a session another tool saved meanwhile is taken, not signed over."""
    login = StubLoginSession({"SESSION": "checked", "token": "checked"})
    monkeypatch.setattr(session_module, "check_cookies_detailed", always_invalid)

    await _keeper(login).check(cast(CourseClient, StubClient()))

    assert login.rejected == {"SESSION": "checked", "token": "checked"}


async def test_renewing_needs_no_check_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 401 inside a Window is proof; the run signs in on it without asking
    the server what it just said. See ADR-0005."""

    def never_called(*_args: Any, **_kwargs: Any) -> Any:
        msg = "a renewal must not check first"
        raise AssertionError(msg)

    monkeypatch.setattr(session_module, "check_cookies_detailed", never_called)
    login = StubLoginSession({"SESSION": "fresh", "token": "fresh"})
    client = StubClient()

    await _keeper(login).renew(cast(CourseClient, client))

    assert login.forced_relogin is True
    assert login.waited_for_a_human is False
    assert client.cookies == {"SESSION": "fresh", "token": "fresh"}


async def test_a_session_file_gone_mid_run_is_renewed_without_a_window() -> None:
    """No browser opens to wait for somebody who is asleep."""
    login = StubLoginSession({})
    await _keeper(login).check(cast(CourseClient, StubClient()))
    assert login.waited_for_a_human is False


async def test_a_session_saved_by_someone_else_ends_the_outage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After a failed sign-in, `rucourse login` run by hand saves a good
    session; the next check takes it, and the run says it is back."""
    told: list[Mail] = []

    class DownSession(StubLoginSession):
        async def interactive_login(self, *_args: Any, **_kwargs: Any) -> Any:
            msg = "登录页面打不开"
            raise TimeoutError(msg)

    keeper = SessionKeeper(
        login_session=cast(Any, DownSession({"SESSION": "fresh", "token": "fresh"})),
        dashboard=RunDashboard(Console(), enabled=False),
        rounds=lambda: 1,
        notify=told.append,
    )
    client = StubClient()
    await keeper.renew(cast(CourseClient, client))
    assert keeper.failed_after == 1

    monkeypatch.setattr(session_module, "check_cookies_detailed", always_valid)
    await keeper.check(cast(CourseClient, client))

    assert keeper.failed_after is None
    assert [mail.title for mail in told] == ["重新登录没有成功", "登录已恢复"]
    assert client.cookies == {"SESSION": "fresh", "token": "fresh"}
