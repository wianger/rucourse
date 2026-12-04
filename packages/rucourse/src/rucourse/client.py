from __future__ import annotations

import asyncio
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import replace
from typing import Any, cast

import httpx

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
    "Simulated-By",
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


def filter_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Keep only allowlisted headers, so no credential is ever persisted."""
    return {key: value for key, value in headers.items() if key in HEADER_ALLOWLIST}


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
WARMUP_URL = "https://jw.ruc.edu.cn/"
# Where the academic system sends a request whose session it no longer knows.
SSO_HOST = "v.ruc.edu.cn"
# Long enough that connections opened just before a round survive to the start
# of it and last through it. httpx's 5s default drops them while we wait.
KEEPALIVE_EXPIRY_SECONDS = 120.0
POOL_HEADROOM = 4
# How many seconds of Peak the warm-up opens connections for. The academic
# system has been measured answering in up to 3.6s, so this many seconds of
# launches is what can be in flight at once.
WARMUP_PEAK_SECONDS = 4


class CourseClient:
    def __init__(
        self,
        *,
        cookies: Mapping[str, str],
        headers: Mapping[str, str],
        settings: CourseSettings,
        server_clock: ServerClock | None = None,
        clock: Clock | None = None,
    ) -> None:
        self.cookies = dict(cookies)
        self.headers = filter_headers(headers)
        self.settings = settings
        self.clock: Clock = clock or SystemClock()
        self.server_clock = server_clock or ServerClock(self.clock)
        self._client: httpx.AsyncClient | None = None
        # The Hard limit is on what reaches the academic system, so it sits
        # where every request leaves: retries, warm-ups and probes included.
        self._hard_limit = RateLimiter(settings.HARD_LIMIT, self.clock)

    @property
    def warmup_size(self) -> int:
        return min(
            self.settings.peak_inflight_cap,
            int(self.settings.HARD_LIMIT * WARMUP_PEAK_SECONDS),
        )

    @property
    def pool_size(self) -> int:
        return self.settings.peak_inflight_cap + POOL_HEADROOM

    async def __aenter__(self) -> CourseClient:
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(
                self.settings.request_timeout_seconds,
                connect=self.settings.connect_timeout_seconds,
                pool=self.settings.pool_timeout_seconds,
            ),
            cookies={"SESSION": self.cookies.get("SESSION", "")},
            headers={"User-Agent": self.headers.get("User-Agent", "")},
            limits=httpx.Limits(
                # Sized for the Peak, which is where the connections are
                # needed, and above its in-flight cap on purpose. A connection
                # that is being retried or closed still counts against the
                # pool for a moment, and with no headroom that shows up as a
                # pool timeout on a request that had a slot and should have
                # gone out.
                max_connections=self.pool_size,
                max_keepalive_connections=self.pool_size,
                keepalive_expiry=KEEPALIVE_EXPIRY_SECONDS,
            ),
        )
        return self

    async def warm_up(self) -> int:
        """Open pooled connections, and return how many answered.

        DNS, TCP and TLS cost seconds on a cold pool -- measured at ~2.4s here.
        Paying that on the first requests of a round means arriving late for
        exactly the requests that decide whether a seat is won.
        """
        if self._client is None:
            msg = "CourseClient must be used as an async context manager."
            raise RuntimeError(msg)

        async def open_one() -> bool:
            try:
                # Not timed against the server's clock: this request pays for
                # DNS, TCP and TLS before it is even sent, so the midpoint of
                # its round trip is a second or more later than the moment the
                # server actually saw it. Feeding that to the clock biases the
                # offset by half a handshake and aims every round of the run
                # early -- silently, because nothing fails.
                await self._request(WARMUP_URL, method="GET", observe=False)
            except httpx.HTTPError:
                return False
            return True

        # Overlapping, so each one has to open its own connection, because a
        # connection opened *during* the Peak costs a handshake at the one
        # moment it matters. Paced by the Hard limit like everything else.
        results = await asyncio.gather(*[open_one() for _ in range(self.warmup_size)])
        opened = sum(results)
        if opened:
            # One more, on a connection that is now open, purely to read a
            # `Date` the clock can trust. It is the cheapest honest sample
            # there is, and without it a run's first round is aimed by a local
            # clock that has never been corrected.
            with suppress(httpx.HTTPError):
                await self._request(WARMUP_URL, method="GET")
        return opened

    async def _request(
        self,
        url: str,
        *,
        method: str,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        json: Any = None,
        observe: bool = True,
    ) -> httpx.Response:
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
        last_error: Exception | None = None
        unanswered = False
        attempts = self.settings.max_request_retries + 1
        for attempt in range(attempts):
            try:
                response = await self._request(
                    SELECTION_URL,
                    method="POST",
                    params=SELECTION_PARAMS,
                    json=payload,
                    headers=headers,
                )
                lost = _session_lost_reason(response)
                if lost is not None:
                    # Proof, not a hunch: every request after this one says the
                    # same until there is a fresh sign-in, so retrying is
                    # spending the slot on a known answer. See ADR-0005.
                    return read_reply(
                        name, {"errorCode": f"{SESSION_LOST_PREFIX}{lost}"}
                    )
                response.raise_for_status()
                raw_data = cast(object, response.json())
                data: dict[str, Any]
                data = (
                    cast(dict[str, Any], raw_data)
                    if isinstance(raw_data, dict)
                    else {
                        "errorCode": "invalid_json",
                        "raw": raw_data,
                    }
                )
                return replace(read_reply(name, data), unanswered=unanswered)
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
                never_left = (
                    httpx.ConnectError,
                    httpx.ConnectTimeout,
                    httpx.PoolTimeout,
                )
                if isinstance(exc, httpx.TransportError):
                    unanswered = unanswered or not isinstance(exc, never_left)
                if isinstance(exc, httpx.ConnectTimeout | httpx.PoolTimeout):
                    # The connection layer is already saturated; trying again
                    # from inside the slot only holds it longer and adds to the
                    # queue that caused the timeout.
                    break
                if isinstance(exc, httpx.HTTPStatusError | ValueError):
                    # The server did answer. Asking a struggling one twice as
                    # often is no help; the Round asks again soon enough.
                    break
                if attempt < attempts - 1:
                    await self.clock.sleep(0.2 * 2**attempt)
        reply = read_reply(name, {"errorCode": _failure_code(last_error)})
        return replace(reply, unanswered=unanswered)


def _session_lost_reason(response: httpx.Response) -> str | None:
    """Why this reply proves the session is gone, or None if it does not.

    An unauthorised status is the plain case. The other is a redirect to the
    single sign-on: the selection endpoint never legitimately redirects, and
    that host is where the academic system sends a stranger.
    """
    if response.status_code == 401:
        return "HTTP 401"
    if response.is_redirect and SSO_HOST in response.headers.get("location", ""):
        return "redirected to sign-on"
    return None


def _failure_code(error: Exception | None) -> str:
    """Name the failure without claiming more than we know.

    A status code or an unreadable body came *from* the server; only a
    transport error means the request never got there, and the run reports
    those two very differently.
    """
    if isinstance(error, httpx.HTTPStatusError):
        return f"{SERVER_ERROR_PREFIX}{error.response.status_code}"
    if isinstance(error, ValueError):
        return "invalid_json"
    return f"{TRANSPORT_ERROR_PREFIX}{type(error).__name__}"
