from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

from .models import course_name

# Verbatim errorCode strings returned by the academic system. Do not translate:
# they are compared against the raw response.
REJECT_ERROR_CODES = {
    "服务器繁忙，请稍后再试！",
    "正在准备数据，请稍后重试...",
    "选课已结束！",
}
FULL_ERROR_CODE = "eywxt.save.stuLimit.error"
TRANSPORT_ERROR_PREFIX = "transport_error:"
SERVER_ERROR_PREFIX = "server_error:"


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
    UNRECOGNISED = "unrecognised"
    """A reply we have no rule for. Counted as unproductive, and warned about."""


# A course in one of these states is finished with, whether or not it was won.
_RESOLVING = frozenset(
    {Outcome.SELECTED, Outcome.ALREADY_TAKEN, Outcome.QUOTA_FULL},
)
# Outcomes that moved nothing forward. The rate maths counts these against the
# accepted rate; NO_SEATS is a real answer to a real question and is not one.
_UNPRODUCTIVE = frozenset(
    {Outcome.REFUSED, Outcome.UNDELIVERED, Outcome.UNRECOGNISED},
)


@dataclass(slots=True, frozen=True)
class SelectionResult:
    course_name: str
    outcome: Outcome
    error_code: str
    response: dict[str, Any]
    message: str
    status: str
    """Short label for the dashboard, without the course name in it."""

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


def _undelivered(name: str, error_code: str, result: dict[str, Any]) -> SelectionResult:
    detail = error_code.removeprefix(TRANSPORT_ERROR_PREFIX)
    return SelectionResult(
        course_name=name,
        outcome=Outcome.UNDELIVERED,
        error_code=error_code,
        response=result,
        message=f"{name} request did not reach the server ({detail})",
        status=f"network: {detail}",
    )


def _refused_with_status(
    name: str, error_code: str, result: dict[str, Any]
) -> SelectionResult:
    status = error_code.removeprefix(SERVER_ERROR_PREFIX)
    return SelectionResult(
        course_name=name,
        outcome=Outcome.REFUSED,
        error_code=error_code,
        response=result,
        message=f"{name} was refused with HTTP {status}",
        status=f"HTTP {status}",
    )


def classify_result(
    payload: Mapping[str, Any],
    result: dict[str, Any],
) -> SelectionResult:
    """Read one reply -- or one synthesised failure -- as a single Outcome.

    The distinction that matters most: a transport failure never reached the
    academic system, while an HTTP status came from it. Reporting the first as
    a server-side refusal blames the university for a local network problem
    and sends the user tuning the wrong knob.
    """
    error_code = str(result.get("errorCode", "unknown"))
    name = course_name(payload)
    if error_code.startswith(TRANSPORT_ERROR_PREFIX):
        return _undelivered(name, error_code, result)
    if error_code.startswith(SERVER_ERROR_PREFIX):
        return _refused_with_status(name, error_code, result)

    known = _KNOWN_CODES.get(error_code)
    if known is not None:
        outcome, message, status = known
        return SelectionResult(
            course_name=name,
            outcome=outcome,
            error_code=error_code,
            response=result,
            message=message.format(name=name),
            status=status,
        )
    # Anything reaching this point is not a reply the server meaningfully
    # processed -- every code it does process is in the table above -- so it
    # counts as unproductive and the runner warns about it once.
    return SelectionResult(
        course_name=name,
        outcome=Outcome.UNRECOGNISED,
        error_code=error_code,
        response=result,
        message=f"{name} request not accepted: {error_code}",
        status=f"rejected: {error_code}",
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
