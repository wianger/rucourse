from __future__ import annotations

from io import StringIO
from typing import Any, cast

import pytest
from rich.console import Console

from rucourse.course import Course
from rucourse.ledger import Ledger
from rucourse.outcome import read_reply
from rucourse.reporting import RunReporter
from rucourse.ui import RunDashboard

COURSE = Course.from_payload({"ktmc_name": "算法", "jczy013id": "2026-2027-1"}, 0)
FULL = "eywxt.save.stuLimit.error"


def _reporter() -> RunReporter:
    return RunReporter(
        ledger=Ledger(),
        dashboard=RunDashboard(Console(file=StringIO()), enabled=False),
        player=cast(Any, None),
    )


def test_a_round_leaves_one_line_saying_what_came_back(
    caplog: pytest.LogCaptureFixture,
) -> None:
    reporter = _reporter()
    reporter.ledger.start_round()
    for code in (FULL, FULL, "server_error:503"):
        reporter.ledger.record_reply(COURSE, read_reply("算法", {"errorCode": code}))

    with caplog.at_level("INFO", logger="rucourse"):
        reporter.end_round(3)

    assert "Round 1: 3 sent, 2 no seats, 1 refused" in caplog.text


def test_an_unknown_error_code_is_warned_about_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    reporter = _reporter()
    for _ in range(3):
        reporter.note(read_reply("算法", {"errorCode": "brand.new"}))
        reporter.note(read_reply("算法", {"errorCode": "transport_error:ReadError"}))
    assert caplog.text.count("brand.new") == caplog.text.count("Unknown errorCode") * 2
    assert caplog.text.count("Unknown errorCode") == 1
    assert "transport_error" not in caplog.text
