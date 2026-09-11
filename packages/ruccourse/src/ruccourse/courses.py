from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, cast

from .client import filter_headers
from .course import Course, renumber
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


def move_course(paths: CoursePaths, position: int, to: int) -> Course:
    """Put the course at *position* at *to*; both counted from 1."""
    entries = load_courses(paths)
    for index in (position, to):
        _check_position(index, entries)
    entries.insert(to - 1, entries.pop(position - 1))
    save_courses(paths, renumber(entries))
    return entries[to - 1]


def remove_course(paths: CoursePaths, position: int) -> Course:
    """Drop the course at *position*, counted from 1."""
    entries = load_courses(paths)
    _check_position(position, entries)
    dropped = entries.pop(position - 1)
    save_courses(paths, renumber(entries))
    return dropped


def _check_position(index: int, entries: Sequence[Course]) -> None:
    if not 1 <= index <= len(entries):
        msg = f"No course at position {index}."
        raise ValueError(msg)


def remember_selected(paths: CoursePaths, name: str, when: datetime) -> None:
    """Note a seat won, so the sidebar can say so after the run is long over."""
    paths.ensure()
    won = load_selected(paths)
    won.append({"name": name, "when": when.isoformat(timespec="seconds")})
    with paths.selected_file.open("w", encoding="utf-8") as file:
        json.dump(won, file, ensure_ascii=False, indent=2)


def load_selected(paths: CoursePaths) -> list[dict[str, str]]:
    if not paths.selected_file.exists():
        return []
    with paths.selected_file.open("r", encoding="utf-8") as file:
        data = cast(object, json.load(file))
    if not isinstance(data, list):
        return []
    entries = [
        cast(Mapping[str, object], entry)
        for entry in cast(list[object], data)
        if isinstance(entry, dict)
    ]
    return [
        {"name": str(entry.get("name", "")), "when": str(entry.get("when", ""))}
        for entry in entries
    ]


def save_headers(paths: CoursePaths, headers: Mapping[str, str]) -> None:
    """Write the replay headers back, allowlisted as they were on the way in."""
    paths.ensure()
    with paths.headers_file.open("w", encoding="utf-8") as file:
        json.dump(filter_headers(headers), file, ensure_ascii=False, indent=2)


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
