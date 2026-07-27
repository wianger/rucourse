from ruccourse.models import classify_result, filter_headers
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


def test_classify_success_is_terminal() -> None:
    result = classify_result({"ktmc_name": "Test Course"}, {"errorCode": "success"})
    assert result.terminal is True
    assert result.selected is True
    assert result.rejected is False


def test_classify_unknown_error_as_rejected() -> None:
    result = classify_result({"ktmc_name": "Test Course"}, {"errorCode": "new.error"})
    assert result.terminal is False
    assert result.selected is False
    assert result.rejected is True


def test_transport_failures_are_not_blamed_on_the_server() -> None:
    """A request that never arrived was not rejected by anyone."""
    result = classify_result(
        {"ktmc_name": "Test Course"},
        {"errorCode": "transport_error:ConnectTimeout"},
    )
    assert result.transport is True
    assert result.terminal is False
    # Still not an accepted request, so the rates must count it as a loss.
    assert result.rejected is True
    assert result.status == "network: ConnectTimeout"


def test_an_http_status_is_not_reported_as_a_transport_failure() -> None:
    """It reached the server; saying otherwise sends the user to check the wifi."""
    result = classify_result(
        {"ktmc_name": "Test Course"}, {"errorCode": "server_error:503"}
    )
    assert result.transport is False
    assert result.rejected is True
    assert result.status == "HTTP 503"


def test_a_server_error_code_is_not_mistaken_for_a_transport_failure() -> None:
    result = classify_result(
        {"ktmc_name": "Test Course"}, {"errorCode": "服务器繁忙，请稍后再试！"}
    )
    assert result.transport is False
    assert result.rejected is True


def test_stats_count_transport_losses_separately() -> None:
    stats = RunStats()
    stats.reset_interval(["Test Course"])
    payload = {"ktmc_name": "Test Course"}
    stats.record(classify_result(payload, {"errorCode": "transport_error:PoolTimeout"}))
    stats.record(classify_result(payload, {"errorCode": "服务器繁忙，请稍后再试！"}))

    assert stats.interval_rejected == 2
    assert stats.interval_transport == 1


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
