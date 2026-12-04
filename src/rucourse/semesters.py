"""Semester codes as the academic system writes them, such as 2026-2027-1."""

from __future__ import annotations

from datetime import date

# The last digit of a code.
SEASONS = {"1": "秋", "2": "春"}


def selectable_code(today: date | None = None) -> str:
    """The semester whose courses are being selected at this time of year."""
    today = today or date.today()
    if 4 <= today.month <= 10:
        return f"{today.year}-{today.year + 1}-1"
    start = today.year if today.month > 10 else today.year - 1
    return f"{start}-{start + 1}-2"


def code2semester(code: str) -> str:
    """Convert a semester code such as 2026-2027-1 to its display label."""
    return f"{code[:9]}学年{SEASONS[code[10]]}季学期"
