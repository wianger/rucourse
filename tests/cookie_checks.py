"""Canned `check_cookies_detailed` replies, shared by the tests that patch it."""

from __future__ import annotations

from ruclogin import CookieCheck


async def always_valid(
    cookies: dict[str, str],
    domain: str = "v",
    *,
    timeout: float = 15.0,
) -> CookieCheck:
    del cookies, domain, timeout
    return CookieCheck(message="ok", reachable=True)


async def always_invalid(
    cookies: dict[str, str],
    domain: str = "v",
    *,
    timeout: float = 15.0,
) -> CookieCheck:
    del cookies, domain, timeout
    return CookieCheck(message=None, reachable=True)


async def unreachable(
    cookies: dict[str, str],
    domain: str = "v",
    *,
    timeout: float = 15.0,
) -> CookieCheck:
    del cookies, domain, timeout
    return CookieCheck(message=None, reachable=False)
