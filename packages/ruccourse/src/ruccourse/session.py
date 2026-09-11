from __future__ import annotations

import logging
from datetime import datetime

from ruclogin import LoginSession, SessionState, check_cookies_detailed

from .client import CourseClient
from .settings import CourseSettings
from .ui import RunDashboard

LOGGER = logging.getLogger("ruccourse")

DOMAIN = "jw"

# What `ruclogin` waits for a sign-in before giving up, when it will not say.
# What a mid-run sign-in may cost. Not `login_timeout_seconds`: that is how
# long to wait for a *person*, and nobody is there. This is the bound on the
# automatic attempt -- three submissions and the reads around them -- which is
# the only kind of sign-in that means anything at three in the morning.
MID_RUN_SIGN_IN_SECONDS = 60.0


class SessionLostError(RuntimeError):
    """The session is gone and cannot be restored from where the run stands.

    Raised rather than logged, because there is nothing useful left for a run
    to do: every request from here on is refused, and a run that carries on
    looks healthy until morning while sending nothing that can succeed.
    """


class SessionKeeper:
    """Keeps a usable session in the client's hands for the length of a run.

    A run is meant to be left alone for hours, and the academic system expires
    a session inside that. The Round itself is the surest check -- a reply the
    system will not honour is proof -- and between Rounds there is one check,
    placed where there is the most slack. Either way, an expired session is
    signed in again at once, carefully: every failure mode here is worse than
    the problem it would be fixing. See ADR-0005.
    """

    def __init__(
        self,
        *,
        login_session: LoginSession,
        settings: CourseSettings,
        dashboard: RunDashboard,
    ) -> None:
        self.login_session = login_session
        self.settings = settings
        self.dashboard = dashboard
        # The dashboard's clock, not a fourth parameter: the time a check
        # happened is shown on the same screen, so it is read on that clock.
        self.clock = dashboard.clock
        self.checked_at: datetime | None = None
        """Local time the Session was last confirmed usable, if ever."""
        self.renewing = False
        """A sign-in is in progress right now."""

    @property
    def reauthentication_seconds(self) -> float:
        """How long a mid-run sign-in may block for.

        Deliberately not `login_timeout_seconds`. That is how long to wait for
        a person to solve a captcha, and it is longer than a whole round -- so
        budgeting for it meant a run could never fit a sign-in and stopped
        instead, even where the automatic one would have taken twenty seconds.
        """
        return MID_RUN_SIGN_IN_SECONDS

    async def cookies(self) -> dict[str, str]:
        """The session to start the run with, signing in if there is none."""
        return await self.login_session.ensure_session(DOMAIN)

    async def check(self, client: CourseClient) -> None:
        """One check between Rounds, and a sign-in if it says the session is gone.

        Only ever called where a sign-in would still fit before the Window:
        the Interlude knows that, and skips the check when it would not.
        """
        cookies = await self.login_session.ensure_session(DOMAIN)
        check = await check_cookies_detailed(
            cookies,
            DOMAIN,
            timeout=self.settings.session_check_timeout_seconds,
        )
        if check.state is SessionState.UNREACHABLE:
            # A timed-out check is not an expired session. Re-authenticating on
            # one would spend a sign-in on nothing; the Round will say for
            # certain, so keep the cookies and carry on.
            LOGGER.warning("Session check did not complete; keeping the session.")
        elif check.state is SessionState.EXPIRED:
            await self.renew(client)
            return
        else:
            self.checked_at = self.clock.now()
        client.update_cookies(cookies)

    async def renew(self, client: CourseClient) -> None:
        """Sign in again, now, without a person.

        Waiting for somebody to appear is five minutes of not sending requests
        followed by the same failure, and the round it costs is the round that
        mattered. A sign-in that does not finish ends the run: this used to be
        logged and stepped over, which meant retrying every ten seconds for
        the rest of the night -- eighteen rounds of a two-hour run, every one
        of them silent, while the run looked perfectly healthy.
        """
        LOGGER.warning("Session expired; signing in again.")
        self.renewing = True
        try:
            # The sign-in prompt and the live table fight over the terminal,
            # and the instructions are what the user needs to read right then.
            with self.dashboard.paused():
                cookies = await self.login_session.interactive_login(
                    domain=DOMAIN, wait_for_human=False
                )
        except (TimeoutError, RuntimeError, OSError) as exc:
            msg = (
                "The session expired and signing in again did not finish "
                f"({exc}). Sign in with `ruccourse login` and start the run "
                "again."
            )
            raise SessionLostError(msg) from exc
        finally:
            self.renewing = False
        self.checked_at = self.clock.now()
        # The client must be handed the fresh cookies, or re-authenticating is
        # a no-op.
        client.update_cookies(cookies)
