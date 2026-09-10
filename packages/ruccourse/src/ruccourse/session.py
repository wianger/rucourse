from __future__ import annotations

import logging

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

# How many checks may pass with an expired session and no room to sign in
# before the run gives up. A wait always begins with room, so a deferral is
# normally resolved by the next one; this is only here so that a run cannot
# defer forever and go quiet, which is the failure the whole of this was
# written to prevent.
MAX_DEFERRALS = 30


class SessionLostError(RuntimeError):
    """The session is gone and cannot be restored from where the run stands.

    Raised rather than logged, because there is nothing useful left for a run
    to do: every request from here on is refused, and a run that carries on
    looks healthy until morning while sending nothing that can succeed.
    """


class SessionKeeper:
    """Keeps a usable session in the client's hands for the length of a run.

    A run is meant to be left alone for hours, and the academic system expires
    a session inside that. So the session is re-checked between rounds and,
    when it has genuinely expired, signed in again -- carefully, because every
    failure mode here is worse than the problem it would be fixing.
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
        self._deferrals = 0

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
        return await self.login_session.get_cookies(cache=True, domain=DOMAIN)

    async def refresh(
        self,
        client: CourseClient,
        *,
        may_reauthenticate: bool = True,
    ) -> None:
        """Re-check the session between rounds, and renew it if it has expired.

        Pass ``may_reauthenticate=False`` when there is no longer room before
        the window for a sign-in. It is not a thing that can be squeezed in:
        it needs a person, and it blocks for as long as it takes them.
        """
        cookies = await self.login_session.get_cookies(cache=True, domain=DOMAIN)
        check = await check_cookies_detailed(
            cookies,
            DOMAIN,
            timeout=self.settings.cookies_check_timeout_seconds,
        )
        if check.state is not SessionState.EXPIRED:
            self._deferrals = 0
        if check.state is SessionState.UNREACHABLE:
            # A timed-out check is not an expired session. Re-authenticating on
            # one would open a browser mid-run and stall the round; the next
            # check is only seconds away, so keep the cookies and carry on.
            LOGGER.warning("Session check did not complete; keeping the session.")
        elif check.state is SessionState.EXPIRED:
            if not may_reauthenticate:
                # No room before the window. Stopping here would cost the whole
                # night to save one round, and a wait always begins with room,
                # so the next one signs in. The round in between runs with a
                # dead session and wins nothing, which is the price.
                self._deferrals += 1
                if self._deferrals > MAX_DEFERRALS:
                    msg = (
                        "The session expired and there was never room to sign "
                        "in again before a round. Sign in with `ruclogin "
                        "login` and start the run again."
                    )
                    raise SessionLostError(msg)
                LOGGER.warning(
                    "Session expired with no room to sign in before the round; "
                    "will sign in during the next wait."
                )
                return
            self._deferrals = 0
            LOGGER.warning("Cookies expired; re-authenticating.")
            try:
                # The sign-in prompt and the live table fight over the terminal,
                # and the instructions are what the user needs to read right then.
                with self.dashboard.paused():
                    # Automatic only. Waiting for somebody to appear is five
                    # minutes of not sending requests followed by the same
                    # failure, and the round it costs is the round that
                    # mattered.
                    cookies = await self.login_session.interactive_login(
                        domain=DOMAIN, wait_for_human=False
                    )
            except (TimeoutError, RuntimeError, OSError) as exc:
                # Nobody was at the keyboard. This used to be logged and
                # stepped over, which meant retrying every ten seconds for the
                # rest of the night -- eighteen rounds of a two-hour run, every
                # one of them silent, while the run looked perfectly healthy.
                msg = (
                    "The session expired and signing in again did not finish "
                    f"({exc}). Sign in with `ruclogin login` and start the run "
                    "again."
                )
                raise SessionLostError(msg) from exc
        # The client must be handed the fresh cookies, or re-authenticating is
        # a no-op.
        client.update_cookies(cookies)
