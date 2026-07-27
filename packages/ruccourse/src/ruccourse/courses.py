from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from typing import Any, cast

from ruclogin import code2semester, gen_semester_codes

from .models import course_name, filter_headers, semester_code
from .paths import CoursePaths

LOGGER = logging.getLogger("ruccourse")

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
)


def load_courses(paths: CoursePaths) -> list[dict[str, Any]]:
    """Read the captured selection payloads, most preferred first."""
    if not paths.courses_file.exists():
        return []
    with paths.courses_file.open("r", encoding="utf-8") as file:
        data = cast(object, json.load(file))
    if not isinstance(data, list):
        msg = f"Malformed course list (expected a JSON array): {paths.courses_file}"
        raise ValueError(msg)
    items = cast(list[object], data)
    return [
        dict(cast(Mapping[str, Any], item).items())
        for item in items
        if isinstance(item, dict)
    ]


def save_courses(paths: CoursePaths, courses: list[dict[str, Any]]) -> None:
    paths.ensure()
    with paths.courses_file.open("w", encoding="utf-8") as file:
        json.dump(courses, file, ensure_ascii=False, indent=2)


def load_headers(paths: CoursePaths) -> dict[str, str]:
    if not paths.headers_file.exists():
        LOGGER.warning("No headers.json found; falling back to a default User-Agent.")
        return {"User-Agent": DEFAULT_USER_AGENT}
    with paths.headers_file.open("r", encoding="utf-8") as file:
        data = cast(object, json.load(file))
    if not isinstance(data, dict):
        return {}
    header_map = cast(Mapping[object, object], data)
    return filter_headers({str(key): str(value) for key, value in header_map.items()})


def semester_label(payload: Mapping[str, Any]) -> str:
    """Render the semester, tolerating a hand-written or stale course file."""
    code = semester_code(payload)
    try:
        return code2semester(code)
    except (IndexError, ValueError):
        LOGGER.warning("Course payload has no usable semester code (jczy013id).")
        return code or "<unknown>"


def validate_courses(courses: list[dict[str, Any]]) -> None:
    """A stale courses.json passes a cookie check and then fails all night."""
    missing = [
        index
        for index, payload in enumerate(courses, start=1)
        if not payload.get("ktmc_name") or not semester_code(payload)
    ]
    if missing:
        msg = (
            f"Course entries {missing} are missing ktmc_name or jczy013id; "
            "re-run `ruccourse collect`."
        )
        raise ValueError(msg)
    codes = {semester_code(payload) for payload in courses}
    if len(codes) > 1:
        msg = (
            f"Course list mixes semesters ({', '.join(sorted(codes))}); "
            "re-run `ruccourse collect`."
        )
        raise ValueError(msg)
    code = codes.pop()
    if code not in gen_semester_codes().split(","):
        LOGGER.warning(
            "Course list is for %s, which is not a current semester code.", code
        )


def describe(courses: list[dict[str, Any]]) -> list[tuple[int, str, str]]:
    """(position, name, semester) for each course, for the `courses` command."""
    return [
        (index, course_name(payload), semester_label(payload))
        for index, payload in enumerate(courses, start=1)
    ]
