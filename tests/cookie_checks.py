"""Canned `check_cookies_detailed` replies, shared by the tests that patch it."""

from ruclogin import CookieCheck, SessionState


async def always_valid(
    cookies: dict[str, str],
    domain: str = "v",
) -> CookieCheck:
    del cookies, domain
    return CookieCheck(state=SessionState.VALID, message="ok")


async def always_invalid(
    cookies: dict[str, str],
    domain: str = "v",
) -> CookieCheck:
    del cookies, domain
    return CookieCheck(state=SessionState.EXPIRED)


async def unreachable(
    cookies: dict[str, str],
    domain: str = "v",
) -> CookieCheck:
    del cookies, domain
    return CookieCheck(state=SessionState.UNREACHABLE)
