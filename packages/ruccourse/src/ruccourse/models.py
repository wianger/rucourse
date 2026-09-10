from __future__ import annotations

from collections.abc import Mapping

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
