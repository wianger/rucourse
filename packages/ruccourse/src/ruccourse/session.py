from __future__ import annotations

import logging

from ruclogin import LoginSession, SessionState, check_cookies_detailed

from .client import CourseClient
from .settings import CourseSettings
from .ui import RunDashboard

LOGGER = logging.getLogger("ruccourse")

DOMAIN = "jw"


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

    async def cookies(self) -> dict[str, str]:
        """The session to start the run with, signing in if there is none."""
        return await self.login_session.get_cookies(cache=True, domain=DOMAIN)

    async def refresh(self, client: CourseClient) -> None:
        """Re-check the session between rounds, and renew it if it has expired."""
        cookies = await self.login_session.get_cookies(cache=True, domain=DOMAIN)
        check = await check_cookies_detailed(
            cookies,
            DOMAIN,
            timeout=self.settings.cookies_check_timeout_seconds,
        )
        if check.state is SessionState.UNREACHABLE:
            # A timed-out check is not an expired session. Re-authenticating on
            # one would open a browser mid-run and stall the round; the next
            # check is only seconds away, so keep the cookies and carry on.
            LOGGER.warning("Session check did not complete; keeping the session.")
        elif check.state is SessionState.EXPIRED:
            LOGGER.warning("Cookies expired; re-authenticating.")
            try:
                # The sign-in prompt and the live table fight over the terminal,
                # and the instructions are what the user needs to read right then.
                with self.dashboard.paused():
                    cookies = await self.login_session.get_cookies(
                        cache=False, domain=DOMAIN
                    )
            except (TimeoutError, RuntimeError, OSError) as exc:
                # Nobody was at the keyboard to finish the sign-in, or the
                # browser would not start. Losing the whole run over that is
                # worse than carrying on: the next check is seconds away, and
                # an unattended run is exactly when this happens.
                LOGGER.warning("Re-authentication failed (%s); still trying.", exc)
                return
        # The client must be handed the fresh cookies, or re-authenticating is
        # a no-op.
        client.update_cookies(cookies)
