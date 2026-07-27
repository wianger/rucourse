from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

# Verbatim errorCode strings returned by the academic system. Do not translate:
# they are compared against the raw response.
REJECT_ERROR_CODES = {
    "服务器繁忙，请稍后再试！",
    "正在准备数据，请稍后重试...",
    "选课已结束！",
}
FULL_ERROR_CODE = "eywxt.save.stuLimit.error"
TRANSPORT_ERROR_PREFIX = "transport_error:"
SERVER_ERROR_PREFIX = "server_error:"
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


@dataclass(slots=True)
class SelectionResult:
    course_name: str
    error_code: str
    response: dict[str, Any]
    terminal: bool
    selected: bool
    rejected: bool
    message: str
    status: str
    """Short label for the dashboard, without the course name in it."""
    transport: bool = False
    """The request never reached the server; nothing was rejected by anyone."""


def course_name(payload: Mapping[str, Any]) -> str:
    return str(payload.get("ktmc_name") or "<unknown>")


def semester_code(payload: Mapping[str, Any]) -> str:
    return str(payload.get("jczy013id") or "")


def filter_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Keep only allowlisted headers, so no credential is ever persisted."""
    return {key: value for key, value in headers.items() if key in HEADER_ALLOWLIST}


def _classify_failed_request(
    name: str,
    error_code: str,
    result: dict[str, Any],
) -> SelectionResult | None:
    """Handle the codes this client synthesises, or None for a real response.

    The distinction that matters: a transport failure never reached the
    academic system, while an HTTP status came from it. Reporting the first as
    a server-side rejection blames the university for a local network problem
    and sends the user tuning the wrong knob.
    """
    if error_code.startswith(TRANSPORT_ERROR_PREFIX):
        detail = error_code.removeprefix(TRANSPORT_ERROR_PREFIX)
        return SelectionResult(
            course_name=name,
            error_code=error_code,
            response=result,
            terminal=False,
            selected=False,
            rejected=True,
            message=f"{name} request did not reach the server ({detail})",
            status=f"network: {detail}",
            transport=True,
        )
    if error_code.startswith(SERVER_ERROR_PREFIX):
        status = error_code.removeprefix(SERVER_ERROR_PREFIX)
        return SelectionResult(
            course_name=name,
            error_code=error_code,
            response=result,
            terminal=False,
            selected=False,
            rejected=True,
            message=f"{name} was refused with HTTP {status}",
            status=f"HTTP {status}",
        )
    return None


def classify_result(
    payload: Mapping[str, Any],
    result: dict[str, Any],
) -> SelectionResult:
    error_code = str(result.get("errorCode", "unknown"))
    name = course_name(payload)
    local = _classify_failed_request(name, error_code, result)
    if local is not None:
        return local
    if error_code == "success":
        return SelectionResult(
            course_name=name,
            error_code=error_code,
            response=result,
            terminal=True,
            selected=True,
            rejected=False,
            message=f"Selected {name}",
            status="selected",
        )
    if error_code == "eywxt.save.msLimit.error":
        return SelectionResult(
            course_name=name,
            error_code=error_code,
            response=result,
            terminal=True,
            selected=False,
            rejected=False,
            message=f"{name} has seats, but the category quota is already used up",
            status="category quota full",
        )
    if error_code == "eywxt.save.cantXkByCopy.error":
        return SelectionResult(
            course_name=name,
            error_code=error_code,
            response=result,
            terminal=True,
            selected=False,
            rejected=False,
            message=f"{name} is already taken; skipping",
            status="already taken",
        )
    if error_code == FULL_ERROR_CODE:
        return SelectionResult(
            course_name=name,
            error_code=error_code,
            response=result,
            terminal=False,
            selected=False,
            rejected=False,
            message=f"{name} has no seats right now",
            status="no seats",
        )
    # Anything reaching this point is not a response the server meaningfully
    # processed -- success, course full, already taken and category-limit all
    # returned above -- so count it as a rejection.
    return SelectionResult(
        course_name=name,
        error_code=error_code,
        response=result,
        terminal=False,
        selected=False,
        rejected=True,
        message=f"{name} request not accepted: {error_code}",
        status=f"rejected: {error_code}",
    )
