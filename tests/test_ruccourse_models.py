from ruccourse.models import filter_headers
from ruccourse.outcome import classify_result
from ruccourse.stats import RunStats


def test_filter_headers_removes_sensitive_values() -> None:
    headers = {
        "User-Agent": "ua",
        "TOKEN": "secret",
        "Cookie": "secret",
        "X-Requested-With": "XMLHttpRequest",
    }
    assert filter_headers(headers) == {
        "User-Agent": "ua",
        "X-Requested-With": "XMLHttpRequest",
    }


def test_stats_count_transport_losses_separately() -> None:
    stats = RunStats()
    stats.reset_interval(["Test Course"])
    payload = {"ktmc_name": "Test Course"}
    stats.record(classify_result(payload, {"errorCode": "transport_error:PoolTimeout"}))
    stats.record(classify_result(payload, {"errorCode": "服务器繁忙，请稍后再试！"}))

    assert stats.interval_unproductive == 2
    assert stats.interval_undelivered == 1


def test_a_late_reply_cannot_relabel_a_course_that_was_won() -> None:
    """The table would end the run showing "no seats" for a course you got."""
    stats = RunStats()
    stats.reset_interval(["Test Course"])
    payload = {"ktmc_name": "Test Course"}
    stats.record(classify_result(payload, {"errorCode": "success"}))
    stats.record(classify_result(payload, {"errorCode": "eywxt.save.stuLimit.error"}))
    stats.record(classify_result(payload, {"errorCode": "transport_error:ReadTimeout"}))

    assert stats.last_status["Test Course"] == "selected"


def test_stats_ignore_late_replies_for_a_resolved_course() -> None:
    stats = RunStats()
    stats.reset_interval(["Test Course"])
    payload = {"ktmc_name": "Test Course"}
    stats.record(classify_result(payload, {"errorCode": "success"}))
    # A request already in flight when the course was secured comes back late.
    stats.record(classify_result(payload, {"errorCode": "server busy"}))
    assert "Test Course" not in stats.course_info
    assert stats.total_requests == 2
    # The late reply must not pad the denominator of the interval rates: only
    # the request that resolved the course counts towards them.
    assert stats.interval_requests == 1
    assert stats.rates()[2] == 0.0
