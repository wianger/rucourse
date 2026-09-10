from ruccourse.course import Course
from ruccourse.outcome import classify_result
from ruccourse.stats import CourseCounter, RunStats, RunTotals


def _course(name: str = "Test Course", position: int = 0) -> Course:
    return Course.from_payload({"ktmc_name": name}, position)


def _started(*courses: Course) -> RunStats:
    stats = RunStats()
    stats.start_round(courses)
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

    assert stats.current_round.unproductive == 2
    assert stats.current_round.undelivered == 1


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

    assert stats.totals.last_status[course.position] == "selected"


def test_late_replies_for_a_resolved_course_are_ignored() -> None:
    course = _course()
    stats = _started(course)
    stats.record(course, classify_result(course.name, {"errorCode": "success"}))
    # A request already in flight when the course was secured comes back late.
    stats.record(course, classify_result(course.name, {"errorCode": "server busy"}))

    assert course.position not in stats.current_round.course_info
    assert stats.totals.total_requests == 2
    # The late reply must not pad the denominator of the interval rates: only
    # the request that resolved the course counts towards them.
    assert stats.current_round.requests == 1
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

    assert stats.totals.resolved == {first.position}
    assert stats.totals.last_status[second.position] == "no seats"
    assert second.position in stats.current_round.course_info
    assert len(stats.totals.course_totals) == 2
    # Both replies did real work; neither may be written off as a duplicate.
    assert stats.current_round.requests == 2


def test_a_new_round_forgets_its_counters_but_not_the_run() -> None:
    """The two lifetimes are the whole point of the split: a round starts clean
    so the loss warning judges tonight's round, while the run keeps its tally."""
    course = _course()
    stats = _started(course)
    stats.record(course, classify_result(course.name, {"errorCode": "server busy"}))

    stats.start_round([course])

    assert stats.current_round.requests == 0
    assert stats.current_round.unproductive == 0
    assert stats.totals.total_requests == 1
    assert stats.totals.course_totals[course.position].total == 1


def test_totals_refuse_a_late_reply_without_being_asked() -> None:
    """The rule used to depend on the caller checking `resolved` first, in the
    right order. It belongs to whoever owns the set."""
    course = _course()
    totals = RunTotals()

    assert totals.record(course, classify_result(course.name, {"errorCode": "success"}))
    late = totals.record(
        course, classify_result(course.name, {"errorCode": "eywxt.save.stuLimit.error"})
    )

    assert late is False
    # The request still happened, so the cumulative count keeps it...
    assert totals.total_requests == 2
    # ...but it must not relabel a course that was won.
    assert totals.last_status[course.position] == "selected"


def test_a_course_counter_says_what_came_back() -> None:
    """Refused and undelivered are the distinction the summary exists to keep.

    The unproductive count alone conflates them, and they send the reader to
    fix completely different things.
    """
    totals = RunTotals()
    course = Course.from_payload({"ktmc_name": "算法"}, 0)
    for code in ["eywxt.save.stuLimit.error"] * 3 + [
        "服务器繁忙，请稍后再试！",
        "transport_error:ConnectTimeout",
    ]:
        totals.record(course, classify_result(course.name, {"errorCode": code}))

    counter = totals.course_totals[0]

    assert counter.total == 5
    # Most common first: the common answer is the story, the rare one a footnote.
    assert counter.summarise() == "3 no seats, 1 refused, 1 undelivered"


def test_a_course_nothing_came_back_for_says_so() -> None:
    assert CourseCounter("算法").summarise() == "no replies"
