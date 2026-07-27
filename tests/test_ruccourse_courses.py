from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from ruccourse.courses import (
    describe,
    load_courses,
    load_headers,
    save_courses,
    semester_label,
    validate_courses,
)
from ruccourse.paths import CoursePaths


def _paths(tmp_path: Path) -> CoursePaths:
    paths = CoursePaths.create(tmp_path)
    paths.ensure()
    return paths


def test_semester_label_tolerates_a_missing_code() -> None:
    assert semester_label({"jczy013id": "2023-2024-1"}).startswith("2023-2024")
    # A hand-written course file must not crash the run with an IndexError.
    assert semester_label({"ktmc_name": "x"}) == "<unknown>"


def test_validate_rejects_payloads_missing_required_fields() -> None:
    with pytest.raises(ValueError, match="ktmc_name or jczy013id"):
        validate_courses([{"ktmc_name": "c"}])


def test_validate_rejects_a_course_list_mixing_semesters() -> None:
    courses = [
        {"ktmc_name": "a", "jczy013id": "2024-2025-1"},
        {"ktmc_name": "b", "jczy013id": "2025-2026-1"},
    ]
    with pytest.raises(ValueError, match="mixes semesters"):
        validate_courses(courses)


def test_missing_course_file_reads_as_empty(tmp_path: Path) -> None:
    assert load_courses(_paths(tmp_path)) == []


def test_malformed_course_file_is_reported_not_ignored(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.courses_file.write_text(json.dumps({"not": "a list"}), encoding="utf-8")
    with pytest.raises(ValueError, match="expected a JSON array"):
        load_courses(paths)


def test_courses_round_trip(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    courses: list[dict[str, Any]] = [
        {"ktmc_name": "算法", "jczy013id": "2024-2025-1"},
        {"ktmc_name": "编译", "jczy013id": "2024-2025-1"},
    ]
    save_courses(paths, courses)

    assert load_courses(paths) == courses
    # Order is the preference order, so it has to survive a round trip.
    assert [name for _, name, _ in describe(load_courses(paths))] == ["算法", "编译"]


def test_headers_fall_back_to_a_user_agent(tmp_path: Path) -> None:
    headers = load_headers(_paths(tmp_path))
    assert "User-Agent" in headers


def test_headers_are_filtered_on_the_way_in(tmp_path: Path) -> None:
    """A hand-edited headers.json must not smuggle a credential into a request."""
    paths = _paths(tmp_path)
    paths.headers_file.write_text(
        json.dumps({"User-Agent": "ua", "Cookie": "secret", "TOKEN": "secret"}),
        encoding="utf-8",
    )
    assert load_headers(paths) == {"User-Agent": "ua"}
