from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import datetime

from ruclogin import (
    LoginSession,
    MissingCredentialsError,
    SessionState,
    check_cookies_detailed,
)

from .client import CourseClient
from .ui import RunDashboard

LOGGER = logging.getLogger("rucourse")

DOMAIN = "jw"

CHECK_TIMEOUT_SECONDS = 30.0


class SessionLostError(RuntimeError):
    """The session is gone and cannot be restored from where the run stands.

    Raised rather than logged: every later request would be refused.
    """


class SessionKeeper:
    """Keeps a usable session in the client's hands for the length of a run.

    Rounds themselves reveal an expired session, and between Rounds there is one
    check; either way it is signed in again at once. See ADR-0005.
    """

    def __init__(
        self,
        *,
        login_session: LoginSession,
        dashboard: RunDashboard,
    ) -> None:
        self.login_session = login_session
        self.dashboard = dashboard
        # The dashboard's clock, not a fourth parameter: the time a check
        # happened is shown on the same screen, so it is read on that clock.
        self.clock = dashboard.clock
        self.checked_at: datetime | None = None
        """Local time the Session was last confirmed usable, if ever."""
        self.renewing = False
        """A sign-in is in progress right now."""

    async def cookies(self, *, checked: bool = False) -> dict[str, str]:
        """The session to start the run with, signing in if there is none.

        *checked*: the pre-flight has just had it accepted by the server, so
        it is not asked again.
        """
        if checked and (cookies := await self.login_session.saved_session(DOMAIN)):
            self.checked_at = self.clock.now()
            return cookies
        return await self.login_session.ensure_session(DOMAIN)

    async def check(self, client: CourseClient) -> None:
        """One check between Rounds, and a sign-in if it says the session is gone.

        Only ever called where a sign-in would still fit before the Window:
        the Interlude knows that, and skips the check when it would not.
        """
        cookies = await self.login_session.saved_session(DOMAIN)
        if cookies is None:
            await self.renew(client)
            return
        check = await check_cookies_detailed(
            cookies,
            DOMAIN,
            timeout=CHECK_TIMEOUT_SECONDS,
        )
        if check.state is SessionState.UNREACHABLE:
            # A timed-out check is not an expired session. Re-authenticating on
            # one would spend a sign-in on nothing; the Round will say for
            # certain, so keep the cookies and carry on.
            LOGGER.warning("登录检查没有完成，继续使用当前登录。")
        elif check.state is SessionState.EXPIRED:
            await self.renew(client, rejected=cookies)
            return
        else:
            self.checked_at = self.clock.now()
        client.update_cookies(cookies)

    async def renew(
        self, client: CourseClient, *, rejected: Mapping[str, str] | None = None
    ) -> None:
        """Sign in again, now, without a person.

        *rejected* is the session found refused, the client's own by default.
        A different one saved meanwhile is another tool's sign-in and is used.
        A sign-in that does not finish ends the run rather than silently retrying.
        """
        LOGGER.warning("登录已失效，重新登录。")
        self.renewing = True
        try:
            # The sign-in prompt and the live table fight over the terminal,
            # and the instructions are what the user needs to read right then.
            with self.dashboard.paused():
                cookies = await self.login_session.interactive_login(
                    domain=DOMAIN,
                    wait_for_human=False,
                    rejected=client.cookies if rejected is None else rejected,
                )
        except MissingCredentialsError as exc:
            # ruclogin's own advice would save them where this tool may not
            # look (under --config-dir); `rucourse login` asks and saves here.
            msg = "登录已失效，没有保存学号和密码。请运行 `rucourse login` 后重新开始。"
            raise SessionLostError(msg) from exc
        except (TimeoutError, RuntimeError, OSError) as exc:
            msg = (
                f"登录已失效，重新登录没有成功（{exc}）。"
                "请运行 `rucourse login` 登录后重新开始。"
            )
            raise SessionLostError(msg) from exc
        finally:
            self.renewing = False
        self.checked_at = self.clock.now()
        # The client must be handed the fresh cookies, or re-authenticating is
        # a no-op.
        client.update_cookies(cookies)
