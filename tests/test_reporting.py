from __future__ import annotations

from io import StringIO
from typing import Any, cast

import pytest
from rich.console import Console

from rucourse.course import Course
from rucourse.ledger import Ledger
from rucourse.mail import Mail, Tone
from rucourse.outcome import read_reply
from rucourse.reporting import RunReporter, summary_text
from rucourse.runner import RunOutcome
from rucourse.ui import RunDashboard

COURSE = Course.from_payload({"ktmc_name": "算法", "jczy013id": "2026-2027-1"}, 0)
FULL = "eywxt.save.stuLimit.error"


def _reporter() -> RunReporter:
    return RunReporter(
        ledger=Ledger(),
        dashboard=RunDashboard(Console(file=StringIO()), enabled=False),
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

    assert "第 1 轮：发出 3 个，无余量 2，被拒绝 1" in caplog.text


def test_an_unknown_error_code_is_warned_about_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    reporter = _reporter()
    for _ in range(3):
        reporter.note(read_reply("算法", {"errorCode": "brand.new"}))
        reporter.note(read_reply("算法", {"errorCode": "transport_error:ReadError"}))
    assert caplog.text.count("brand.new") == caplog.text.count("不认识的 errorCode") * 2
    assert caplog.text.count("不认识的 errorCode") == 1
    assert "transport_error" not in caplog.text


class _Recording:
    def __init__(self) -> None:
        self.sent: list[Mail] = []

    def send(self, mail: Mail) -> None:
        self.sent.append(mail)

    def wait(self, timeout: float | None = None) -> None:
        del timeout


def test_the_reporter_sends_the_messages_a_night_is_about() -> None:
    notifier = _Recording()
    reporter = RunReporter(
        ledger=Ledger(),
        dashboard=RunDashboard(Console(), enabled=False),
        notifier=cast(Any, notifier),
    )
    reporter.announce(
        read_reply("算法", {"errorCode": "success"}), removed=True, won=True
    )
    reporter.announce(
        read_reply("算法", {"errorCode": "eywxt.save.stuLimit.error"}),
        removed=True,
        won=False,
    )
    reporter.summary(
        RunOutcome(
            selected=["算法"],
            pending=["编译原理"],
            per_course=[],
            requests=120,
            elapsed=3725.0,
            reason="到了停止时间",
        )
    )
    won, summary = notifier.sent
    assert (won.title, won.tone) == ("选上了 算法", Tone.GOOD)
    assert summary.title == "已停止：到了停止时间"
    assert ("用时", "1 小时 02 分") in summary.facts
    assert ("请求", "120 个") in summary.facts
    assert [(s.label, s.items) for s in summary.sections] == [
        ("选上了", ("算法",)),
        ("还没选上", ("编译原理",)),
    ]


def test_a_run_stopped_by_an_error_sends_one_red_summary() -> None:
    """The error and what was won, together: not an alarm and then a summary."""
    notifier = _Recording()
    reporter = RunReporter(
        ledger=Ledger(),
        dashboard=RunDashboard(Console(), enabled=False),
        notifier=cast(Any, notifier),
    )
    reporter.summary(
        RunOutcome(
            selected=["算法"],
            pending=["编译原理"],
            per_course=[],
            requests=120,
            elapsed=60.0,
            reason="登录失效，且没能重新登录",
            error="登录已失效，重新登录被拒绝。",
        )
    )
    [mail] = notifier.sent
    assert (mail.title, mail.tone) == ("运行已停止", Tone.BAD)
    assert mail.body == ("登录已失效，重新登录被拒绝。",)
    assert [s.label for s in mail.sections] == ["选上了", "还没选上"]


def test_summary_text_leaves_out_what_there_is_none_of() -> None:
    text = summary_text(
        RunOutcome(
            selected=[],
            pending=[],
            per_course=[],
            requests=0,
            elapsed=9.0,
        )
    )
    assert text == "已停止：被中断 · 9 秒 内发出 0 个请求"


def test_a_course_settled_without_a_seat_does_not_vanish() -> None:
    text = summary_text(
        RunOutcome(
            selected=["A"],
            pending=[],
            per_course=[],
            requests=3,
            elapsed=9.0,
            dropped=[("B", "时间冲突")],
        )
    )
    assert text.splitlines()[-1] == "停止尝试 B（时间冲突）"


def test_the_ledger_keeps_courses_settled_without_a_seat() -> None:
    ledger = Ledger()
    ledger.start_round()
    quota = read_reply("算法", {"errorCode": "eywxt.save.msLimit.error"})
    ledger.record_reply(COURSE, quota)
    # Later replies for the same course change nothing.
    ledger.record_reply(COURSE, quota)
    ledger.record_reply(COURSE, read_reply("算法", {"errorCode": FULL}))
    assert ledger.dropped == [("算法", "类别限额已满")]


def test_a_win_overtaken_by_already_taken_is_not_dropped() -> None:
    """Two requests in flight: the second's "already taken" can come back
    before the first's success. The course was won; it is not given up."""
    ledger = Ledger()
    ledger.start_round()
    ledger.record_reply(
        COURSE, read_reply("算法", {"errorCode": "eywxt.save.cantXkByCopy.error"})
    )
    ledger.record_reply(COURSE, read_reply("算法", {"errorCode": "success"}))
    assert ledger.selected == ["算法"]
    assert ledger.dropped == []
