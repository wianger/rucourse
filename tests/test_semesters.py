from datetime import date

import pytest

from rucourse.semesters import code2semester, selectable_code


def test_a_code_reads_as_a_semester() -> None:
    assert code2semester("2026-2027-1") == "2026-2027学年秋季学期"
    assert code2semester("2026-2027-2") == "2026-2027学年春季学期"


@pytest.mark.parametrize(
    ("today", "code"),
    [
        (date(2026, 9, 12), "2026-2027-1"),
        (date(2026, 12, 5), "2026-2027-2"),
        (date(2027, 2, 20), "2026-2027-2"),
        (date(2027, 6, 10), "2027-2028-1"),
    ],
)
def test_the_semester_being_selected(today: date, code: str) -> None:
    assert selectable_code(today) == code
