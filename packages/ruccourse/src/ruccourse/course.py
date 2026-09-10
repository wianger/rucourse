from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ruclogin import gen_semester_codes

NAME_FIELD = "ktmc_name"
SEMESTER_FIELD = "jczy013id"


@dataclass(slots=True, frozen=True)
class Course:
    """One thing a seat is wanted in.

    The payload is the captured selection request, kept verbatim: it is
    replayed byte for byte, and this type reads exactly two fields out of it.
    Everything above the repository handles Courses, never raw dictionaries --
    which is what lets two courses that happen to share a name stay apart.
    """

    name: str
    semester_code: str
    position: int
    """Preference rank, 0 being most wanted. 0-based because the weighting in
    the runner is ``weight ** position`` and the top choice must weigh 1."""
    payload: dict[str, Any]

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any], position: int) -> Course:
        return cls(
            name=str(payload.get(NAME_FIELD) or "<unknown>"),
            semester_code=str(payload.get(SEMESTER_FIELD) or ""),
            position=position,
            payload=dict(payload),
        )

    @property
    def row(self) -> int:
        """Position as the CLI shows it, counting from 1."""
        return self.position + 1

    def at(self, position: int) -> Course:
        """The same course at a new preference rank."""
        return Course(
            name=self.name,
            semester_code=self.semester_code,
            position=position,
            payload=self.payload,
        )


def renumber(courses: Sequence[Course]) -> list[Course]:
    """Re-rank a reordered list, so no Course carries a stale position."""
    return [course.at(position) for position, course in enumerate(courses)]


def validate_courses(courses: Sequence[Course]) -> None:
    """A stale courses.json passes a cookie check and then fails all night."""
    incomplete = [
        course.row for course in courses if not course.semester_code or not course.name
    ]
    if incomplete:
        msg = (
            f"Course entries {incomplete} are missing {NAME_FIELD} or "
            f"{SEMESTER_FIELD}; re-run `ruccourse collect`."
        )
        raise ValueError(msg)
    codes = {course.semester_code for course in courses}
    if len(codes) > 1:
        msg = (
            f"Course list mixes semesters ({', '.join(sorted(codes))}); "
            "re-run `ruccourse collect`."
        )
        raise ValueError(msg)


def is_current_semester(code: str) -> bool:
    return code in gen_semester_codes().split(",")
