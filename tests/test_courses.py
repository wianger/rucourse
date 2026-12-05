from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import pytest

from rucourse.course import Course, renumber, validate_courses
from rucourse.courses import load_courses, load_headers, save_courses, save_headers
from rucourse.paths import CoursePaths


def _course(name: str, code: str = "2024-2025-1", position: int = 0) -> Course:
    return Course.from_payload({"ktmc_name": name, "jczy013id": code}, position)


def _paths(tmp_path: Path) -> CoursePaths:
    paths = CoursePaths.create(tmp_path)
    paths.ensure()
    return paths


def test_semester_label_tolerates_a_missing_code() -> None:
    assert _course("x", "2023-2024-1").semester_label.startswith("2023-2024")
    # A hand-written course file must not crash the run with an IndexError.
    assert Course.from_payload({"ktmc_name": "x"}, 0).semester_label == "<unknown>"


def test_validate_rejects_payloads_missing_required_fields() -> None:
    with pytest.raises(ValueError, match="ktmc_name 或 jczy013id"):
        validate_courses([Course.from_payload({"ktmc_name": "c"}, 0)])


def test_validate_rejects_a_course_list_mixing_semesters() -> None:
    courses = [_course("a", "2024-2025-1", 0), _course("b", "2025-2026-1", 1)]
    with pytest.raises(ValueError, match="混有多个学期"):
        validate_courses(courses)


def test_missing_course_file_reads_as_empty(tmp_path: Path) -> None:
    assert load_courses(_paths(tmp_path)) == []


def test_malformed_course_file_is_reported_not_ignored(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.courses_file.write_text(json.dumps({"not": "a list"}), encoding="utf-8")
    with pytest.raises(ValueError, match="应为 JSON 数组"):
        load_courses(paths)


def test_courses_round_trip(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    courses = [_course("算法", position=0), _course("编译", position=1)]
    save_courses(paths, courses)

    assert load_courses(paths) == courses
    # The file on disk is still a plain list of the captured payloads.
    assert json.loads(paths.courses_file.read_text(encoding="utf-8")) == [
        course.payload for course in courses
    ]
    # Order is the preference order, so it has to survive a round trip.
    assert [course.name for course in load_courses(paths)] == ["算法", "编译"]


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


def test_reordering_renumbers_so_no_position_goes_stale() -> None:
    """A stale position would mis-weight the course for the rest of the run."""
    courses = [_course("算法", position=0), _course("编译", position=1)]
    courses.insert(0, courses.pop(1))
    reordered = renumber(courses)
    assert [course.name for course in reordered] == ["编译", "算法"]
    assert [course.position for course in reordered] == [0, 1]


def test_a_corrupt_course_file_names_itself_and_the_remedy(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.courses_file.write_text("[{", encoding="utf-8")
    with pytest.raises(ValueError, match="格式有误") as caught:
        load_courses(paths)
    assert str(paths.courses_file) in str(caught.value)
    assert "rucourse collect" in str(caught.value)


def test_saving_leaves_no_scratch_file_behind(tmp_path: Path) -> None:
    """The list is replaced whole: a crash mid-write must not leave an
    empty list for the next run to refuse, nor a half-written sibling."""
    paths = _paths(tmp_path)
    save_courses(paths, [_course("算法")])
    save_courses(paths, [_course("算法"), _course("编译", position=1)])
    assert [course.name for course in load_courses(paths)] == ["算法", "编译"]
    assert sorted(p.name for p in paths.data_dir.iterdir()) == ["courses.json"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_the_captured_requests_are_owner_only(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    save_courses(paths, [_course("算法", position=0)])
    save_headers(paths, {"User-Agent": "ua"})
    assert stat.S_IMODE(paths.data_dir.stat().st_mode) == 0o700
    for file in (paths.courses_file, paths.headers_file):
        assert stat.S_IMODE(file.stat().st_mode) == 0o600
