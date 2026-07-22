from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any, cast

import httpx

from .models import SelectionResult, classify_result, filter_headers
from .settings import CourseSettings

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


class CourseClient:
    def __init__(
        self,
        *,
        cookies: Mapping[str, str],
        headers: Mapping[str, str],
        settings: CourseSettings,
    ) -> None:
        self.cookies = dict(cookies)
        self.headers = filter_headers(headers)
        self.settings = settings
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> CourseClient:
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(self.settings.request_timeout_seconds),
            cookies={"SESSION": self.cookies.get("SESSION", "")},
            headers={"User-Agent": self.headers.get("User-Agent", "")},
            limits=httpx.Limits(
                max_connections=self.settings.max_concurrent_requests,
                max_keepalive_connections=self.settings.max_concurrent_requests,
            ),
        )
        return self

    def update_cookies(self, cookies: Mapping[str, str]) -> None:
        """Adopt cookies from a re-login; otherwise requests keep a stale SESSION."""
        self.cookies = dict(cookies)
        if self._client is not None:
            self._client.cookies.clear()
            self._client.cookies.set("SESSION", self.cookies.get("SESSION", ""))

    async def __aexit__(self, *_exc: object) -> None:
        if self._client is not None:
            await self._client.aclose()

    async def select(self, payload: dict[str, Any]) -> SelectionResult:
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
        attempts = self.settings.max_request_retries + 1
        for attempt in range(attempts):
            try:
                response = await self._client.post(
                    SELECTION_URL,
                    params=SELECTION_PARAMS,
                    json=payload,
                    headers=headers,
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
                return classify_result(payload, data)
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
                if attempt < attempts - 1:
                    await asyncio.sleep(0.2 * 2**attempt)
        return classify_result(
            payload,
            {"errorCode": f"transport_error:{type(last_error).__name__}"},
        )
