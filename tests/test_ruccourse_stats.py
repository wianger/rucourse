from ruccourse.course import Course
from ruccourse.outcome import classify_result
from ruccourse.stats import RunStats


def _course(name: str = "Test Course", position: int = 0) -> Course:
    return Course.from_payload({"ktmc_name": name}, position)


def _started(*courses: Course) -> RunStats:
    stats = RunStats()
    stats.reset_interval(courses)
    return stats


def test_undelivered_losses_are_counted_separately() -> None:
    course = _course()
    stats = _started(course)
    stats.record(
        course,
        classify_result(course.name, {"errorCode": "transport_error:PoolTimeout"}),
    )
    stats.record(
        course, classify_result(course.name, {"errorCode": "服务器繁忙，请稍后再试！"})
    )

    assert stats.interval_unproductive == 2
    assert stats.interval_undelivered == 1


def test_a_late_reply_cannot_relabel_a_course_that_was_won() -> None:
    """The table would end the run showing "no seats" for a course you got."""
    course = _course()
    stats = _started(course)
    stats.record(course, classify_result(course.name, {"errorCode": "success"}))
    stats.record(
        course, classify_result(course.name, {"errorCode": "eywxt.save.stuLimit.error"})
    )
    stats.record(
        course,
        classify_result(course.name, {"errorCode": "transport_error:ReadTimeout"}),
    )

    assert stats.last_status[course.position] == "selected"


def test_late_replies_for_a_resolved_course_are_ignored() -> None:
    course = _course()
    stats = _started(course)
    stats.record(course, classify_result(course.name, {"errorCode": "success"}))
    # A request already in flight when the course was secured comes back late.
    stats.record(course, classify_result(course.name, {"errorCode": "server busy"}))

    assert course.position not in stats.course_info
    assert stats.total_requests == 2
    # The late reply must not pad the denominator of the interval rates: only
    # the request that resolved the course counts towards them.
    assert stats.interval_requests == 1
    assert stats.rates()[2] == 0.0


def test_two_sections_sharing_a_name_are_counted_apart() -> None:
    """Two sections of one course carry the same ktmc_name.

    Keyed by name, winning the first put that name in `resolved`, and every
    reply for the second was then discarded as a late duplicate -- so the
    dashboard showed one row, the run stopped counting a course it was still
    requesting, and a seat could be won without anyone being told.
    """
    first, second = _course("算法", 0), _course("算法", 1)
    stats = _started(first, second)

    stats.record(first, classify_result(first.name, {"errorCode": "success"}))
    stats.record(
        second, classify_result(second.name, {"errorCode": "eywxt.save.stuLimit.error"})
    )

    assert stats.resolved == {first.position}
    assert stats.last_status[second.position] == "no seats"
    assert second.position in stats.course_info
    assert len(stats.course_totals) == 2
    # Both replies did real work; neither may be written off as a duplicate.
    assert stats.interval_requests == 2
