"""Canned `check_cookies_detailed` replies, shared by the tests that patch it."""

from ruclogin import CHECK_TIMEOUT_SECONDS, CookieCheck, SessionState


async def always_valid(
    cookies: dict[str, str],
    domain: str = "v",
    *,
    timeout: float = CHECK_TIMEOUT_SECONDS,
) -> CookieCheck:
    del cookies, domain, timeout
    return CookieCheck(state=SessionState.VALID, message="ok")


async def always_invalid(
    cookies: dict[str, str],
    domain: str = "v",
    *,
    timeout: float = CHECK_TIMEOUT_SECONDS,
) -> CookieCheck:
    del cookies, domain, timeout
    return CookieCheck(state=SessionState.EXPIRED)


async def unreachable(
    cookies: dict[str, str],
    domain: str = "v",
    *,
    timeout: float = CHECK_TIMEOUT_SECONDS,
) -> CookieCheck:
    del cookies, domain, timeout
    return CookieCheck(state=SessionState.UNREACHABLE)
