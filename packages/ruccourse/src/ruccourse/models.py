from __future__ import annotations

from collections.abc import Mapping
from typing import Any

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


def course_name(payload: Mapping[str, Any]) -> str:
    return str(payload.get("ktmc_name") or "<unknown>")


def semester_code(payload: Mapping[str, Any]) -> str:
    return str(payload.get("jczy013id") or "")


def filter_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Keep only allowlisted headers, so no credential is ever persisted."""
    return {key: value for key, value in headers.items() if key in HEADER_ALLOWLIST}
