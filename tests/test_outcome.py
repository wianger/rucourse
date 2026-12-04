from rucourse.outcome import REJECT_ERROR_CODES, Outcome, read_reply


def _classify(code: str):
    return read_reply("Test Course", {"errorCode": code})


def test_success_is_selected_and_resolved() -> None:
    reply = _classify("success")
    assert reply.outcome is Outcome.SELECTED
    assert reply.resolved is True
    assert reply.unproductive is False


def test_no_seats_is_a_real_answer_not_a_loss() -> None:
    """The course is simply full; the request did its job and must not count
    against the accepted rate, or every quiet round looks like a failure."""
    reply = _classify("eywxt.save.stuLimit.error")
    assert reply.outcome is Outcome.NO_SEATS
    assert reply.resolved is False
    assert reply.unproductive is False


def test_already_taken_resolves_without_being_selected() -> None:
    reply = _classify("eywxt.save.cantXkByCopy.error")
    assert reply.outcome is Outcome.ALREADY_TAKEN
    assert reply.resolved is True
    assert reply.selected is False


def test_a_spent_category_quota_resolves_the_course() -> None:
    reply = _classify("eywxt.save.msLimit.error")
    assert reply.outcome is Outcome.QUOTA_FULL
    assert reply.resolved is True
    assert reply.selected is False


def test_an_unknown_code_is_unrecognised_and_unproductive() -> None:
    reply = _classify("new.error")
    assert reply.outcome is Outcome.UNRECOGNISED
    assert reply.resolved is False
    assert reply.unproductive is True


def test_a_request_that_never_arrived_is_undelivered() -> None:
    """It was not refused: nobody at the university ever saw it."""
    reply = _classify("transport_error:ConnectTimeout")
    assert reply.outcome is Outcome.UNDELIVERED
    assert reply.undelivered is True
    # Still not an accepted request, so the rates must count it as a loss.
    assert reply.unproductive is True
    assert reply.status == "network: ConnectTimeout"


def test_an_http_status_is_refused_not_undelivered() -> None:
    """It reached the server; saying otherwise sends the user to check the wifi."""
    reply = _classify("server_error:503")
    assert reply.outcome is Outcome.REFUSED
    assert reply.undelivered is False
    assert reply.status == "HTTP 503"


def test_a_busy_server_is_refused_not_undelivered() -> None:
    """The request arrived and was declined, which is what Refused means.

    It used to fall through to UNRECOGNISED, which reads on the dashboard as
    "unrecognised: 服务器繁忙" -- inviting the reader to go looking for a reply
    we had failed to understand, when in fact we understand it perfectly.
    """
    reply = _classify("服务器繁忙，请稍后再试！")
    assert reply.outcome is Outcome.REFUSED
    assert reply.undelivered is False
    assert reply.unproductive is True
    assert reply.status == "server busy"


def test_every_refusal_the_system_speaks_is_recognised() -> None:
    for code in REJECT_ERROR_CODES:
        assert _classify(code).outcome is Outcome.REFUSED


def test_an_unauthorised_code_is_a_lost_session() -> None:
    """The academic system can say it with HTTP 200 and this in the body."""
    reply = read_reply("算法", {"errorCode": "security.httpstatu.401.1006"})
    assert reply.outcome is Outcome.SESSION_LOST
