import pytest

from rucourse.frame import format_duration


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(9, "9 秒"), (139, "2 分 19 秒"), (18720, "5 小时 12 分"), (-1, "0 秒")],
)
def test_format_duration(seconds: float, text: str) -> None:
    assert format_duration(seconds) == text
