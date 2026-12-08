from dataclasses import replace

from rucourse.closure import NOT_FOUND
from rucourse.course import Course
from rucourse.ledger import ENOUGH_TO_JUDGE, Ledger
from rucourse.outcome import read_reply

COURSE = Course.from_payload({"ktmc_name": "算法", "jczy013id": "2026-2027-1"}, 0)
FULL = "eywxt.save.stuLimit.error"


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


def test_a_lost_winning_reply_is_still_a_win() -> None:
    """The retry's "already taken" is the only word that the seat is ours."""
    ledger = Ledger()
    ledger.start_round()
    # Sent, and the answer lost on the way back.
    lost = replace(
        read_reply("算法", {"errorCode": "transport_error:ReadTimeout"}),
        unanswered=True,
    )
    ledger.record_reply(COURSE, ledger.interpret(COURSE, lost))
    taken = read_reply("算法", {"errorCode": "eywxt.save.cantXkByCopy.error"})
    verdict = ledger.record_reply(COURSE, ledger.interpret(COURSE, taken))
    assert verdict.won
    assert ledger.selected == ["算法"]
    assert ledger.dropped == []
    # The screen shows it as any other win.
    assert ledger.courses[COURSE.position].last_reply == "选上"


def test_a_closed_system_takes_a_whole_round_of_not_found() -> None:
    """One "not found" is noise; a Round of nothing else is a closed system."""
    not_found = read_reply("算法", {"errorCode": NOT_FOUND})
    ledger = Ledger()
    ledger.start_round()
    for _ in range(ENOUGH_TO_JUDGE - 1):
        ledger.record_reply(COURSE, not_found)
    assert not ledger.closed_for_the_night()
    ledger.record_reply(COURSE, not_found)
    assert ledger.closed_for_the_night()
    ledger.record_reply(COURSE, read_reply("算法", {"errorCode": FULL}))
    assert not ledger.closed_for_the_night()


def test_two_sections_of_one_course_are_each_won() -> None:
    """Listed as alternatives, they share a name; a win is per Course."""
    second = Course.from_payload({"ktmc_name": "算法", "jczy013id": "2026-2027-1"}, 1)
    ledger = Ledger()
    ledger.start_round()
    success = read_reply("算法", {"errorCode": "success"})

    assert ledger.record_reply(COURSE, success).won
    assert not ledger.record_reply(COURSE, success).won
    assert ledger.record_reply(second, success).won


def test_every_course_has_a_row_before_any_reply() -> None:
    """A run held until morning shows its list, in preference order, all night."""
    second = Course.from_payload({"ktmc_name": "编译", "jczy013id": "2026-2027-1"}, 1)
    ledger = Ledger()
    ledger.expect([COURSE, second])
    ledger.start_round()
    ledger.record_reply(second, read_reply("编译", {"errorCode": FULL}))
    assert [(name, sent) for name, sent, _ in ledger.per_course()] == [
        ("算法", 0),
        ("编译", 1),
    ]
