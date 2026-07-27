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
