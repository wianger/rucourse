import logging
from collections.abc import Callable, Mapping
from datetime import datetime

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
        rounds: Callable[[], int],
        notify: Callable[[Mail], None] | None = None,
    ) -> None:
        self.login_session = login_session
        self.dashboard = dashboard
        self.notify = notify
        """Where a failed or recovered sign-in is told to someone away."""
        self.rounds = rounds
        """How many Rounds the run has started."""
        self.failed_after: int | None = None
        """The Round the last sign-in failed after, while the session is lost.

        A sign-in that did not finish is left for the next Interlude: the page
        or captcha that failed it is unlikely to be different seconds on. One
        try per Interlude, counted in Rounds rather than minutes, so a few
        seconds either way never skip one."""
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
        check = await check_cookies_detailed(cookies, DOMAIN)
        if check.state is SessionState.UNREACHABLE:
            # A timed-out check is not an expired session. Re-authenticating on
            # one would spend a sign-in on nothing; the Round will say for
            # certain, so keep the cookies and carry on.
            LOGGER.warning("登录检查没有完成，继续使用当前登录。")
        elif check.state is SessionState.EXPIRED:
            await self.renew(client, rejected=cookies)
            return
        else:
            # Saved by someone else meanwhile, such as `rucourse login`.
            self._recovered("登录已恢复")
            self.checked_at = self.clock.now()
        client.update_cookies(cookies)

    async def renew(
        self, client: CourseClient, *, rejected: Mapping[str, str] | None = None
    ) -> None:
        """Sign in again, now, without a person.

        *rejected* is the session found refused, the client's own by default.
        A different one saved meanwhile is another tool's sign-in and is used.
        A sign-in that does not finish leaves the session lost until a later
        Interlude tries again, for as long as the run lasts: Rounds are only
        at the Marks, and stopping would miss all the rest.
        """
        if self.failed_after == self.rounds():
            LOGGER.info("这次空闲里重新登录已经失败过，下一轮之后再试。")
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
        except WrongPasswordError as exc:
            # Trying again would only bring a lock closer. In our own words:
            # ruclogin's advice names its own command, which under
            # --config-dir saves somewhere this tool does not look.
            cleared = "，保存的密码已清除" if exc.forgotten else ""
            msg = (
                f"登录已失效，重新登录时学号或密码错误{cleared}。"
                "请运行 `rucourse login` 输入新密码后重新开始。"
            )
            raise SessionLostError(msg) from exc
        except AccountLockedError as exc:
            # Any submission now only prolongs the lock.
            msg = (
                "登录已失效，账号已被锁定或冻结，期间再登录只会延长锁定。"
                "请等解锁后运行 `rucourse login`，再重新开始。"
            )
            raise SessionLostError(msg) from exc
        except (TimeoutError, RuntimeError, OSError) as exc:
            first = self.failed_after is None
            self.failed_after = self.rounds()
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
        self._recovered("重新登录成功")
        self.checked_at = self.clock.now()
        # The client must be handed the fresh cookies, or re-authenticating is
        # a no-op.
        client.update_cookies(cookies)

    def _recovered(self, title: str) -> None:
        """End an outage a failed sign-in began, saying so once."""
        if self.failed_after is None:
            return
        self.failed_after = None
        LOGGER.info("%s，继续运行。", title)
        if self.notify is not None:
            self.notify(Mail(title, Tone.GOOD, body=("继续运行。",)))
