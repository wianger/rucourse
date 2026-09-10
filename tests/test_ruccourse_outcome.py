from ruccourse.outcome import REJECT_ERROR_CODES, Outcome, classify_result


def _classify(code: str):
    return classify_result("Test Course", {"errorCode": code})


def test_success_is_selected_and_resolved() -> None:
    result = _classify("success")
    assert result.outcome is Outcome.SELECTED
    assert result.resolved is True
    assert result.unproductive is False


def test_no_seats_is_a_real_answer_not_a_loss() -> None:
    """The course is simply full; the request did its job and must not count
    against the accepted rate, or every quiet round looks like a failure."""
    result = _classify("eywxt.save.stuLimit.error")
    assert result.outcome is Outcome.NO_SEATS
    assert result.resolved is False
    assert result.unproductive is False


def test_already_taken_resolves_without_being_selected() -> None:
    result = _classify("eywxt.save.cantXkByCopy.error")
    assert result.outcome is Outcome.ALREADY_TAKEN
    assert result.resolved is True
    assert result.selected is False


def test_a_spent_category_quota_resolves_the_course() -> None:
    result = _classify("eywxt.save.msLimit.error")
    assert result.outcome is Outcome.QUOTA_FULL
    assert result.resolved is True
    assert result.selected is False


def test_an_unknown_code_is_unrecognised_and_unproductive() -> None:
    result = _classify("new.error")
    assert result.outcome is Outcome.UNRECOGNISED
    assert result.resolved is False
    assert result.unproductive is True


def test_a_request_that_never_arrived_is_undelivered() -> None:
    """It was not refused: nobody at the university ever saw it."""
    result = _classify("transport_error:ConnectTimeout")
    assert result.outcome is Outcome.UNDELIVERED
    assert result.undelivered is True
    # Still not an accepted request, so the rates must count it as a loss.
    assert result.unproductive is True
    assert result.status == "network: ConnectTimeout"


def test_an_http_status_is_refused_not_undelivered() -> None:
    """It reached the server; saying otherwise sends the user to check the wifi."""
    result = _classify("server_error:503")
    assert result.outcome is Outcome.REFUSED
    assert result.undelivered is False
    assert result.status == "HTTP 503"


def test_a_busy_server_is_refused_not_undelivered() -> None:
    """The request arrived and was declined, which is what Refused means.

    It used to fall through to UNRECOGNISED, which reads on the dashboard as
    "unrecognised: 服务器繁忙" -- inviting the reader to go looking for a reply
    we had failed to understand, when in fact we understand it perfectly.
    """
    result = _classify("服务器繁忙，请稍后再试！")
    assert result.outcome is Outcome.REFUSED
    assert result.undelivered is False
    assert result.unproductive is True
    assert result.status == "server busy"


def test_every_refusal_the_system_speaks_is_recognised() -> None:
    for code in REJECT_ERROR_CODES:
        assert _classify(code).outcome is Outcome.REFUSED
