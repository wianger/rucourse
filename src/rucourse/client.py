from __future__ import annotations

from collections.abc import Mapping
from contextlib import suppress
from dataclasses import replace
from typing import Any, cast

import httpx2

from .clock import Clock, ServerClock, SystemClock
from .outcome import (
    SERVER_ERROR_PREFIX,
    SESSION_LOST_PREFIX,
    TRANSPORT_ERROR_PREFIX,
    Reply,
    read_reply,
)
from .pacing import RateLimiter
from .settings import CourseSettings

# The only headers ever copied from a capture or persisted to headers.json.
# An allowlist, not a denylist: a new header the academic system starts
# sending must be reviewed before it can carry a credential into a file.
HEADER_ALLOWLIST = {
    "Accept",
    "Accept-Language",
    "Cache-Control",
    "Connection",
    "Content-Type",
    "Origin",
    "Pragma",
    "Referer",
    "Sec-Fetch-Dest",
    "Sec-Fetch-Mode",
    "Sec-Fetch-Site",
    "User-Agent",
    "X-Requested-With",
    "app",
    "locale",
    "sec-ch-ua",
    "sec-ch-ua-mobile",
    "sec-ch-ua-platform",
    "userAgent",
    "userRoleCode",
}


# Header names are case-insensitive and Playwright reports them in lower case,
# so the allowlist is matched by lower-cased name and written back as listed.
_CANONICAL_NAMES = {name.lower(): name for name in HEADER_ALLOWLIST}

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
)


def filter_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Keep only allowlisted headers, so no credential is ever persisted."""
    kept: dict[str, str] = {}
    for key, value in headers.items():
        name = _CANONICAL_NAMES.get(key.lower())
        if name is not None:
            kept[name] = value
    return kept


SELECTION_URL = (
    "https://jw.ruc.edu.cn/resService/jwxtpt/v1/xsd/"
    "stuCourseCenterController/saveStuXkByRmdx"
)
SELECTION_PARAMS = {
    "resourceCode": "XSMH0303",
    "apiCode": (
        "jw.xsd.courseCenter.controller.StuCourseCenterController.saveStuXkByRmdx"
    ),
}
HOME_URL = "https://jw.ruc.edu.cn/"
# Where the academic system sends a request whose session it no longer knows.
SSO_HOST = "v.ruc.edu.cn"
# Long enough that a connection lasts through a Window; httpx's default is 5s.
KEEPALIVE_EXPIRY_SECONDS = 120.0
# A selection request that has not answered by now is not going to. Opening a
# connection has its own budget: DNS, TCP and TLS take seconds here.
TIMEOUT = httpx2.Timeout(10, connect=15, pool=15)


class CourseClient:
    def __init__(
        self,
        *,
        cookies: Mapping[str, str],
        headers: Mapping[str, str],
        server_clock: ServerClock | None = None,
        clock: Clock | None = None,
    ) -> None:
        self.cookies = dict(cookies)
        self.headers = filter_headers(headers)
        self.clock: Clock = clock or SystemClock()
        self.server_clock = server_clock or ServerClock(self.clock)
        self._client: httpx2.AsyncClient | None = None
        # The Hard limit is on what reaches the academic system, so it sits
        # where every request leaves: probes included.
        self._hard_limit = RateLimiter(CourseSettings.HARD_LIMIT, self.clock)

    async def __aenter__(self) -> CourseClient:
        self._client = httpx2.AsyncClient(
            timeout=TIMEOUT,
            cookies={"SESSION": self.cookies.get("SESSION", "")},
            headers={
                "User-Agent": self.headers.get("User-Agent") or DEFAULT_USER_AGENT
            },
            limits=httpx2.Limits(
                max_connections=100, keepalive_expiry=KEEPALIVE_EXPIRY_SECONDS
            ),
        )
        return self

    async def read_clock(self) -> None:
        """Learn the server's time before anything is aimed by it."""
        with suppress(httpx2.HTTPError):
            # Twice, because the first pays for the handshake, which would bias
            # the estimate by half of it.
            await self._request(HOME_URL, method="GET", observe=False)
            await self._request(HOME_URL, method="GET")

    async def _request(
        self,
        url: str,
        *,
        method: str,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        json: Any = None,
        observe: bool = True,
    ) -> httpx2.Response:
        """Send one request, timing it against the server's clock unless told not to."""
        assert self._client is not None
        await self._hard_limit.wait()
        sent_at = self.server_clock.local_time()
        response = await self._client.request(
            method,
            url,
            params=params,
            headers=headers,
            json=json,
        )
        if observe:
            self.server_clock.observe(
                response.headers.get("date"),
                sent_at=sent_at,
                received_at=self.server_clock.local_time(),
            )
        return response

    def update_cookies(self, cookies: Mapping[str, str]) -> None:
        """Adopt cookies from a re-login; otherwise requests keep a stale SESSION."""
        self.cookies = dict(cookies)
        if self._client is not None:
            self._client.cookies.clear()
            self._client.cookies.set("SESSION", self.cookies.get("SESSION", ""))

    async def __aexit__(self, *_exc: object) -> None:
        if self._client is not None:
            await self._client.aclose()

    async def select(self, name: str, payload: dict[str, Any]) -> Reply:
        if self._client is None:
            msg = "CourseClient must be used as an async context manager."
            raise RuntimeError(msg)
        headers = dict(self.headers)
        headers.update(
            {
                "Accept": "application/json, text/plain, */*",
                "TOKEN": self.cookies.get("token", ""),
            }
        )
        # Sent once. A retry could go out after the Window has closed, and
        # the next Round asks again anyway.
        try:
            response = await self._request(
                SELECTION_URL,
                method="POST",
                params=SELECTION_PARAMS,
                json=payload,
                headers=headers,
            )
        except httpx2.HTTPError as exc:
            never_left = (
                httpx2.ConnectError,
                httpx2.ConnectTimeout,
                httpx2.PoolTimeout,
            )
            reply = read_reply(name, {"errorCode": _failure_code(exc)})
            # A request that may have arrived could have won the seat.
            sent = isinstance(exc, httpx2.TransportError) and not isinstance(
                exc, never_left
            )
            return replace(reply, unanswered=sent)
        lost = _session_lost_reason(response)
        if lost is not None:
            # See ADR-0005.
            return read_reply(name, {"errorCode": f"{SESSION_LOST_PREFIX}{lost}"})
        try:
            response.raise_for_status()
            raw_data = cast(object, response.json())
        except (httpx2.HTTPError, ValueError) as exc:
            return read_reply(name, {"errorCode": _failure_code(exc)})
        data: dict[str, Any] = (
            cast(dict[str, Any], raw_data)
            if isinstance(raw_data, dict)
            else {"errorCode": "invalid_json", "raw": raw_data}
        )
        return read_reply(name, data)


def _session_lost_reason(response: httpx2.Response) -> str | None:
    """Why this reply proves the session is gone, or None if it does not.

    A 401, or a redirect to the single sign-on, which the selection endpoint
    never legitimately does.
    """
    if response.status_code == 401:
        return "HTTP 401"
    if response.is_redirect and SSO_HOST in response.headers.get("location", ""):
        return "被重定向到登录页"
    return None


def _failure_code(error: Exception | None) -> str:
    """Name the failure without claiming more than we know.

    Only a transport error means the request never reached the server.
    """
    if isinstance(error, httpx2.HTTPStatusError):
        return f"{SERVER_ERROR_PREFIX}{error.response.status_code}"
    if isinstance(error, ValueError):
        return "invalid_json"
    return f"{TRANSPORT_ERROR_PREFIX}{type(error).__name__}"
