from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from typing import Any, cast

from ruclogin import code2semester

from .course import Course, is_current_semester
from .models import filter_headers
from .paths import CoursePaths

LOGGER = logging.getLogger("ruccourse")

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
)


def load_courses(paths: CoursePaths) -> list[Course]:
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
        Course.from_payload(cast(Mapping[str, Any], item), position)
        for position, item in enumerate(items)
        if isinstance(item, dict)
    ]


def save_courses(paths: CoursePaths, courses: Sequence[Course]) -> None:
    """Write the payloads back, in preference order and otherwise untouched."""
    paths.ensure()
    with paths.courses_file.open("w", encoding="utf-8") as file:
        json.dump(
            [course.payload for course in courses], file, ensure_ascii=False, indent=2
        )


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


# Rendering, still here only until the CLI takes it over.
def semester_label(course: Course) -> str:
    """Render the semester, tolerating a hand-written or stale course file."""
    try:
        return code2semester(course.semester_code)
    except (IndexError, ValueError):
        LOGGER.warning("Course payload has no usable semester code (jczy013id).")
        return course.semester_code or "<unknown>"


def describe(courses: Sequence[Course]) -> list[tuple[int, str, str]]:
    """(row, name, semester) for each course, for the `courses` command."""
    return [(course.row, course.name, semester_label(course)) for course in courses]


def warn_if_not_current(courses: Sequence[Course]) -> None:
    """A course list for last year passes every other check and wins nothing."""
    for code in {course.semester_code for course in courses}:
        if not is_current_semester(code):
            LOGGER.warning(
                "Course list is for %s, which is not a current semester code.", code
            )
