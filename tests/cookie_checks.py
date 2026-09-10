"""Canned `check_cookies_detailed` replies, shared by the tests that patch it."""

from __future__ import annotations

from ruclogin import CookieCheck, SessionState


async def always_valid(
    cookies: dict[str, str],
    domain: str = "v",
    *,
    timeout: float = 15.0,
) -> CookieCheck:
    del cookies, domain, timeout
    return CookieCheck(state=SessionState.VALID, message="ok")


async def always_invalid(
    cookies: dict[str, str],
    domain: str = "v",
    *,
    timeout: float = 15.0,
) -> CookieCheck:
    del cookies, domain, timeout
    return CookieCheck(state=SessionState.EXPIRED)


async def unreachable(
    cookies: dict[str, str],
    domain: str = "v",
    *,
    timeout: float = 15.0,
) -> CookieCheck:
    del cookies, domain, timeout
    return CookieCheck(state=SessionState.UNREACHABLE)
