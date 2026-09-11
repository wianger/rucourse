from __future__ import annotations

from timeit import default_timer as timer
from typing import Any, cast

import pytest
from rich.console import Console
from ruccourse.course import Course
from ruccourse.ledger import Ledger
from ruccourse.outcome import REJECT_ERROR_CODES, classify_result
from ruccourse.pacing import RateController, RateLimiter
from ruccourse.reporting import RunReporter
from ruccourse.runner import RunOutcome
from ruccourse.settings import CourseSettings
from ruccourse.stats import RunStats
from ruccourse.ui import RunDashboard

FULL = "eywxt.save.stuLimit.error"
BUSY = "服务器繁忙，请稍后再试！"


def _courses(count: int) -> list[Course]:
    return [
        Course.from_payload({"ktmc_name": f"course-{index}"}, index)
        for index in range(count)
    ]


class SilentPlayer:
    """The chime has its own tests; here it must not open an audio device."""

    def __init__(self) -> None:
        self.played = 0
        self.stopped = 0

    def play(self) -> None:
        self.played += 1

    def stop(self) -> None:
        self.stopped += 1


def _reporter(**overrides: Any) -> tuple[RunReporter, RunStats]:
    settings = CourseSettings(**overrides)
    ledger = Ledger()
    stats = ledger.stats
    reporter = RunReporter(
        settings=settings,
        ledger=ledger,
        dashboard=RunDashboard(Console(), enabled=False),
        controller=RateController(RateLimiter(settings.requests_per_second), settings),
        known_error_codes=REJECT_ERROR_CODES,
        player=cast(Any, SilentPlayer()),
    )
    return reporter, stats


def test_report_stays_quiet_while_the_rates_are_still_warming_up(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Early in a round the replies have not landed, so the rate always reads low."""
    reporter, stats = _reporter(requests_per_second=2)
    stats.start_round(_courses(1))
    # Ten seconds in with two replies: well under the throughput threshold.
    stats.current_round.started_at = timer() - 10
    stats.current_round.requests = 2
    stats.current_round.course_info[0].total = 2

    with caplog.at_level("WARNING", logger="ruccourse"):
        reporter.report(1)

    assert caplog.records == []


def test_report_warns_once_requests_are_actually_refused(
    caplog: pytest.LogCaptureFixture,
) -> None:
    reporter, stats = _reporter(requests_per_second=2)
    stats.start_round(_courses(1))
    stats.current_round.started_at = timer() - 10
    stats.current_round.requests = 6
    stats.current_round.unproductive = 6
    stats.current_round.course_info[0].total = 6
    stats.current_round.course_info[0].unproductive = 6

    with caplog.at_level("WARNING", logger="ruccourse"):
        reporter.report(1)

    assert "refused" in caplog.text


def test_report_warns_once_per_round_not_once_per_interval(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The same line every two seconds is fifteen copies of one fact."""
    reporter, stats = _reporter(requests_per_second=2)
    stats.start_round(_courses(1))
    stats.current_round.started_at = timer() - 10
    stats.current_round.requests = 6
    stats.current_round.unproductive = 6
    stats.current_round.course_info[0].total = 6
    stats.current_round.course_info[0].unproductive = 6

    with caplog.at_level("WARNING", logger="ruccourse"):
        for _ in range(5):
            reporter.report(1)

    assert len(caplog.records) == 1


def test_report_names_the_network_when_requests_never_arrived(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Saying "rejected" would send the user tuning the wrong knob."""
    reporter, stats = _reporter(requests_per_second=2)
    stats.start_round(_courses(1))
    stats.current_round.started_at = timer() - 10
    stats.current_round.requests = 6
    stats.current_round.unproductive = 6
    stats.current_round.undelivered = 5
    stats.current_round.course_info[0].total = 6
    stats.current_round.course_info[0].unproductive = 6

    with caplog.at_level("WARNING", logger="ruccourse"):
        reporter.report(1)

    assert "never reached the server" in caplog.text
    assert "refused" not in caplog.text


def test_a_handful_of_replies_is_not_a_loss_rate(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """One refusal in the first tick of a round is not "100% refused".

    Saying so is how a warning teaches people to ignore warnings -- and it is
    the first thing a stranger meets in a simulated run.
    """
    reporter, stats = _reporter(requests_per_second=2)
    stats.start_round(_courses(1))
    stats.current_round.started_at = timer() - 10
    stats.current_round.requests = 1
    stats.current_round.unproductive = 1
    stats.current_round.course_info[0].total = 1
    stats.current_round.course_info[0].unproductive = 1

    with caplog.at_level("WARNING", logger="ruccourse"):
        reporter.report(1)

    assert caplog.records == []


def test_summary_lists_selected_and_remaining(
    caplog: pytest.LogCaptureFixture,
) -> None:
    reporter, _stats = _reporter()
    with caplog.at_level("INFO", logger="ruccourse"):
        reporter.summary(
            RunOutcome(
                selected=["course-0"],
                pending=["course-1"],
                per_course=[],
                wins=[],
                requests=1,
                elapsed=75.0,
                record_file=None,
            )
        )
    text = caplog.text
    assert "1m15s" in text
    assert "Selected: course-0" in text
    assert "Still unselected: course-1" in text


def test_an_unknown_error_code_is_warned_about_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """One line the first time, then silence: a round can produce hundreds."""
    reporter, _stats = _reporter()
    result = classify_result("course-0", {"errorCode": "something.new"})

    with caplog.at_level("WARNING", logger="ruccourse"):
        for _ in range(5):
            reporter.note(result)

    assert len(caplog.records) == 1
    assert "something.new" in caplog.text


def test_an_undelivered_request_is_not_blamed_on_the_server(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """It already reads as "network: ..." in the table; warning about it as an
    unrecognised server reply points the finger in the wrong direction."""
    reporter, _stats = _reporter()

    with caplog.at_level("WARNING", logger="ruccourse"):
        reporter.note(
            classify_result("c", {"errorCode": "transport_error:ReadTimeout"})
        )

    assert caplog.records == []


def test_the_rate_controller_never_exceeds_the_hard_limit() -> None:
    settings = CourseSettings(
        enabled_dynamic_requests=True,
        requests_per_second=5,
        request_speed_hard_limit=6,
        peak_requests_per_second=6,
    )
    limiter = RateLimiter(5.9)
    controller = RateController(limiter, settings)

    for _ in range(20):
        controller.adjust(true_reqs=0.0, round_requests=50)

    assert limiter.rate <= settings.request_speed_hard_limit


def test_the_rate_controller_ignores_a_round_too_small_to_read() -> None:
    """Under five requests the rate is noise, and acting on noise oscillates."""
    settings = CourseSettings(enabled_dynamic_requests=True, requests_per_second=5)
    limiter = RateLimiter(5.0)
    controller = RateController(limiter, settings)

    controller.adjust(true_reqs=0.0, round_requests=4)

    assert limiter.rate == 5.0


def test_summary_says_what_the_academic_system_said(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A run that won nothing must still say why, per course.

    "Still unselected" alone cannot distinguish a full course from a refused
    one from a network that was never carrying the requests -- three findings
    with three different answers, only one worth changing a setting over.
    """
    reporter, stats = _reporter()
    courses = _courses(2)
    stats.start_round(courses)
    for _ in range(3):
        stats.record(courses[0], classify_result("course-0", {"errorCode": FULL}))
    stats.record(courses[1], classify_result("course-1", {"errorCode": BUSY}))

    with caplog.at_level("INFO", logger="ruccourse"):
        reporter.summary(
            RunOutcome(
                selected=[],
                pending=["course-0", "course-1"],
                per_course=[
                    (c.name, c.total, c.summarise())
                    for c in stats.totals.course_totals.values()
                ],
                wins=[],
                requests=4,
                elapsed=10.0,
                record_file=None,
            )
        )

    assert "course-0: 3 requests -- 3 no seats" in caplog.text
    assert "course-1: 1 requests -- 1 refused" in caplog.text
