from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any

# Verbatim errorCode strings returned by the academic system, each with the
# short label the dashboard shows. Do not translate the keys: they are compared
# against the raw response.
REFUSAL_LABELS = {
    "服务器繁忙，请稍后再试！": "server busy",
    "正在准备数据，请稍后重试...": "preparing data",
    "选课已结束！": "selection closed",
}
REJECT_ERROR_CODES = set(REFUSAL_LABELS)
FULL_ERROR_CODE = "eywxt.save.stuLimit.error"
TRANSPORT_ERROR_PREFIX = "transport_error:"
SERVER_ERROR_PREFIX = "server_error:"
SESSION_LOST_PREFIX = "session_lost:"


def describe_replies(outcomes: Mapping[Outcome, int] | Mapping[str, int]) -> str:
    """Replies in the academic system's own terms, commonest first: the
    common one is the story and the rare one is the footnote."""
    if not outcomes:
        return "no replies"
    ranked = sorted(outcomes.items(), key=lambda item: -item[1])
    return ", ".join(
        f"{count} {name.value if isinstance(name, Outcome) else name}"
        for name, count in ranked
    )


class Outcome(Enum):
    """What became of one selection request. Exactly one of these is true.

    This replaced four overlapping booleans (`terminal`, `selected`,
    `rejected`, `transport`), which between them could describe sixteen states
    of which six were real -- and which forced every reader to reconstruct the
    category from the combination. The category is the thing; the flags are
    derived from it below.
    """

    SELECTED = "selected"
    """A seat was won."""
    NO_SEATS = "no seats"
    """The course is full right now. Worth asking again."""
    ALREADY_TAKEN = "already taken"
    """This course is already on the timetable."""
    QUOTA_FULL = "quota full"
    """Seats exist, but the shared category quota is spent."""
    REFUSED = "refused"
    """The academic system received the request and declined it."""
    UNDELIVERED = "undelivered"
    """The request never reached the academic system."""
    SESSION_LOST = "session lost"
    """The academic system no longer knows who is asking. Not a refusal: the
    request was fine, the Session behind it is gone, and every request until
    a fresh sign-in will say the same. See ADR-0005."""
    UNRECOGNISED = "unrecognised"
    """A reply we have no rule for. Counted as unproductive, and warned about."""


# A course in one of these states is finished with, whether or not it was won.
_RESOLVING = frozenset(
    {Outcome.SELECTED, Outcome.ALREADY_TAKEN, Outcome.QUOTA_FULL},
)
# Outcomes that moved nothing forward. The rate maths counts these against the
# accepted rate; NO_SEATS is a real answer to a real question and is not one.
_UNPRODUCTIVE = frozenset(
    {
        Outcome.REFUSED,
        Outcome.UNDELIVERED,
        Outcome.UNRECOGNISED,
        Outcome.SESSION_LOST,
    },
)


@dataclass(slots=True, frozen=True)
class Reply:
    course_name: str
    outcome: Outcome
    error_code: str
    response: dict[str, Any]
    message: str
    status: str
    """Short label for the dashboard, without the course name in it."""
    sent_at: datetime | None = None
    """Local clock, when the request went out. Stamped by the Round."""
    latency: float | None = None
    """Seconds until the reply came back. Stamped by the Round."""
    unanswered: bool = False
    """An attempt before this answer may have reached the academic system
    without its own answer coming back."""

    @property
    def resolved(self) -> bool:
        """This course needs no more requests."""
        return self.outcome in _RESOLVING

    @property
    def selected(self) -> bool:
        return self.outcome is Outcome.SELECTED

    @property
    def unproductive(self) -> bool:
        """This request moved nothing forward, whoever's fault that was."""
        return self.outcome in _UNPRODUCTIVE

    @property
    def undelivered(self) -> bool:
        """It never reached the server, so nobody refused anything."""
        return self.outcome is Outcome.UNDELIVERED

    @property
    def session_lost(self) -> bool:
        return self.outcome is Outcome.SESSION_LOST


def _session_lost(name: str, error_code: str, response: dict[str, Any]) -> Reply:
    detail = error_code.removeprefix(SESSION_LOST_PREFIX)
    return Reply(
        course_name=name,
        outcome=Outcome.SESSION_LOST,
        error_code=error_code,
        response=response,
        message=f"{name}: the session is gone ({detail})",
        status="session lost",
    )


def _undelivered(name: str, error_code: str, response: dict[str, Any]) -> Reply:
    detail = error_code.removeprefix(TRANSPORT_ERROR_PREFIX)
    return Reply(
        course_name=name,
        outcome=Outcome.UNDELIVERED,
        error_code=error_code,
        response=response,
        message=f"{name} request did not reach the server ({detail})",
        status=f"network: {detail}",
    )


def _refused_with_status(name: str, error_code: str, response: dict[str, Any]) -> Reply:
    status = error_code.removeprefix(SERVER_ERROR_PREFIX)
    return Reply(
        course_name=name,
        outcome=Outcome.REFUSED,
        error_code=error_code,
        response=response,
        message=f"{name} was refused with HTTP {status}",
        status=f"HTTP {status}",
    )


def read_reply(
    name: str,
    response: dict[str, Any],
) -> Reply:
    """Read one reply -- or one synthesised failure -- as a single Outcome.

    The distinction that matters most: a transport failure never reached the
    academic system, while an HTTP status came from it. Reporting the first as
    a server-side refusal blames the university for a local network problem
    and sends the user tuning the wrong knob.
    """
    error_code = str(response.get("errorCode", "unknown"))
    if error_code.startswith(TRANSPORT_ERROR_PREFIX):
        return _undelivered(name, error_code, response)
    if error_code.startswith(SERVER_ERROR_PREFIX):
        return _refused_with_status(name, error_code, response)
    if error_code.startswith(SESSION_LOST_PREFIX):
        return _session_lost(name, error_code, response)

    known = _KNOWN_CODES.get(error_code)
    if known is not None:
        outcome, message, status = known
        return Reply(
            course_name=name,
            outcome=outcome,
            error_code=error_code,
            response=response,
            message=message.format(name=name),
            status=status,
        )
    # Anything reaching this point is not a reply the server meaningfully
    # processed -- every code it does process is in the table above -- so it
    # counts as unproductive and the runner warns about it once.
    return Reply(
        course_name=name,
        outcome=Outcome.UNRECOGNISED,
        error_code=error_code,
        response=response,
        message=f"{name} request not accepted: {error_code}",
        status=f"unrecognised: {error_code}",
    )


# errorCode -> (outcome, message template, dashboard label).
_KNOWN_CODES: dict[str, tuple[Outcome, str, str]] = {
    "success": (Outcome.SELECTED, "Selected {name}", "selected"),
    "eywxt.save.msLimit.error": (
        Outcome.QUOTA_FULL,
        "{name} has seats, but the category quota is already used up",
        "category quota full",
    ),
    "eywxt.save.cantXkByCopy.error": (
        Outcome.ALREADY_TAKEN,
        "{name} is already taken; skipping",
        "already taken",
    ),
    FULL_ERROR_CODE: (
        Outcome.NO_SEATS,
        "{name} has no seats right now",
        "no seats",
    ),
}

# The academic system's own refusals. They belong in the table above rather
# than falling through to UNRECOGNISED: the request arrived and was declined,
# which is what Refused means, and reporting "unrecognised: 服务器繁忙" invites
# the reader to go looking for a reply we failed to understand.
_KNOWN_CODES.update(
    {
        code: (
            Outcome.REFUSED,
            f"{{name}} was refused: {label}",
            label,
        )
        for code, label in REFUSAL_LABELS.items()
    }
)
