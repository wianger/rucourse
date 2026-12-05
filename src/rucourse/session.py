from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta

from ruclogin import (
    AccountLockedError,
    LoginSession,
    MissingCredentialsError,
    SessionState,
    WrongPasswordError,
    check_cookies_detailed,
)

from .client import CourseClient
from .mail import Mail, Tone
from .ui import RunDashboard

LOGGER = logging.getLogger("rucourse")

DOMAIN = "jw"

CHECK_TIMEOUT_SECONDS = 30.0
# After a sign-in that did not finish, the next is left for a later Interlude:
# the page or the captcha that failed it is unlikely to be different seconds on.
RETRY_GAP = timedelta(minutes=5)


class SessionLostError(RuntimeError):
    """The session is gone and no sign-in can bring it back without a person:
    no saved password, a wrong one, or a locked account.

    Raised rather than logged: every later request would be refused. A sign-in
    that merely did not finish is not this; it is tried again later.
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
        notify: Callable[[Mail], None] | None = None,
    ) -> None:
        self.login_session = login_session
        self.dashboard = dashboard
        self.notify = notify
        """Where a failed or recovered sign-in is told to someone away."""
        self.failed_at: datetime | None = None
        """When the last sign-in failed, while the session is still lost."""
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
        A sign-in that does not finish leaves the session lost until a later
        Interlude tries again, for as long as the run lasts: seat releases
        are only at fixed times, and stopping would miss all the rest.
        """
        now = self.clock.now()
        if self.failed_at is not None and now - self.failed_at < RETRY_GAP:
            LOGGER.info("上次重新登录刚失败，下次空闲时再试。")
            return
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
        except (WrongPasswordError, AccountLockedError) as exc:
            # Trying again would only bring a lock closer, or prolong one.
            msg = (
                f"登录已失效，重新登录被拒绝（{exc}）。"
                "请运行 `rucourse login` 后重新开始。"
            )
            raise SessionLostError(msg) from exc
        except (TimeoutError, RuntimeError, OSError) as exc:
            first = self.failed_at is None
            self.failed_at = self.clock.now()
            msg = (
                f"登录已失效，重新登录没有成功（{exc}）。"
                "下次空闲时会再试，直到停止时间。"
            )
            LOGGER.warning(msg)
            # Once per outage: a night of retries is not a night of email.
            if first and self.notify is not None:
                self.notify(Mail("重新登录没有成功", Tone.WARN, body=(msg,)))
            return
        finally:
            self.renewing = False
        if self.failed_at is not None:
            self.failed_at = None
            LOGGER.info("重新登录成功，继续运行。")
            if self.notify is not None:
                self.notify(Mail("重新登录成功", Tone.GOOD, body=("继续运行。",)))
        self.checked_at = self.clock.now()
        # The client must be handed the fresh cookies, or re-authenticating is
        # a no-op.
        client.update_cookies(cookies)
