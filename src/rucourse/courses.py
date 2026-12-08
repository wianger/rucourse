import json
import logging
from collections.abc import Mapping, Sequence
from typing import Any, cast

from ruclogin.paths import write_atomically

from .client import filter_headers
from .course import Course
from .paths import CoursePaths

LOGGER = logging.getLogger("rucourse")


def load_courses(paths: CoursePaths) -> list[Course]:
    """Read the captured selection payloads, most preferred first."""
    if not paths.courses_file.exists():
        return []
    try:
        data = cast(object, json.loads(paths.courses_file.read_text(encoding="utf-8")))
    except ValueError as exc:
        # Not pydantic's "Expecting value: line 1 column 1": the reader needs
        # to know which file, and that re-capturing replaces it.
        msg = (
            f"课程列表 {paths.courses_file} 格式有误（{exc}），"
            "请运行 `rucourse collect --replace` 重新抓取。"
        )
        raise ValueError(msg) from None
    # Every entry a course: one skipped would shift the numbers `courses
    # remove` goes by.
    items = cast(list[object], data) if isinstance(data, list) else None
    if items is None or not all(isinstance(item, dict) for item in items):
        msg = (
            f"课程列表 {paths.courses_file} 格式有误（应为课程组成的 JSON 数组），"
            "请运行 `rucourse collect --replace` 重新抓取。"
        )
        raise ValueError(msg)
    return [
        Course.from_payload(cast(Mapping[str, Any], item), position)
        for position, item in enumerate(items)
    ]


def save_courses(paths: CoursePaths, courses: Sequence[Course]) -> None:
    """Write the payloads back, in preference order and otherwise untouched."""
    paths.ensure()
    write_atomically(
        paths.courses_file,
        json.dumps(
            [course.payload for course in courses], ensure_ascii=False, indent=2
        ),
    )


def remove_course(paths: CoursePaths, position: int) -> Course:
    """Drop the course at *position*, counted from 1."""
    entries = load_courses(paths)
    if not 1 <= position <= len(entries):
        msg = f"第 {position} 位没有课程。"
        raise ValueError(msg)
    dropped = entries.pop(position - 1)
    save_courses(paths, entries)
    return dropped


def save_headers(paths: CoursePaths, headers: Mapping[str, str]) -> None:
    """Write the replay headers back, allowlisted as they were on the way in."""
    paths.ensure()
    write_atomically(
        paths.headers_file,
        json.dumps(filter_headers(headers), ensure_ascii=False, indent=2),
    )


def load_headers(paths: CoursePaths) -> dict[str, str]:
    if not paths.headers_file.exists():
        LOGGER.warning("没有 headers.json，使用默认 User-Agent。")
        return {}
    try:
        data = cast(object, json.loads(paths.headers_file.read_text(encoding="utf-8")))
    except ValueError as exc:
        msg = (
            f"请求头 {paths.headers_file} 格式有误（{exc}），"
            "请重新运行 `rucourse collect`。"
        )
        raise ValueError(msg) from None
    if not isinstance(data, dict):
        return {}
    header_map = cast(Mapping[object, object], data)
    return filter_headers({str(key): str(value) for key, value in header_map.items()})
