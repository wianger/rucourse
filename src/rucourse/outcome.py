from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

from ruclogin.auth import JW_UNAUTHORISED

# Verbatim errorCode strings returned by the academic system, each with the
# short label the dashboard shows. Do not translate the keys: they are compared
# against the raw response.
REFUSAL_LABELS = {
    "服务器繁忙，请稍后再试！": "服务器繁忙",
    "正在准备数据，请稍后重试...": "正在准备数据",
}
# The selection period is over: no request can win anything until the next one.
SELECTION_OVER_CODE = "选课已结束！"
FULL_ERROR_CODE = "eywxt.save.stuLimit.error"
TRANSPORT_ERROR_PREFIX = "transport_error:"
SERVER_ERROR_PREFIX = "server_error:"
SESSION_LOST_PREFIX = "session_lost:"
# How the academic system says "not signed in" in a reply it answers with HTTP 200.
UNAUTHORISED_PREFIX = JW_UNAUTHORISED


def describe_replies(outcomes: Mapping[Outcome, int]) -> str:
    """Replies in the academic system's own terms, commonest first."""
    if not outcomes:
        return "没有回复"
    ranked = sorted(outcomes.items(), key=lambda item: -item[1])
    return "，".join(f"{name.value} {count}" for name, count in ranked)


class Outcome(Enum):
    """What became of one selection request. Exactly one of these is true."""

    SELECTED = "选上"
    """A seat was won."""
    NO_SEATS = "无余量"
    """The course is full right now. Worth asking again."""
    ALREADY_TAKEN = "已选过"
    """This course is already on the timetable."""
    QUOTA_FULL = "类别限额已满"
    """Seats exist, but the shared category quota is spent."""
    REFUSED = "被拒绝"
    """The academic system received the request and declined it."""
    UNDELIVERED = "没送达"
    """The request never reached the academic system."""
    SESSION_LOST = "登录失效"
    """The Session is gone; every request until a fresh sign-in says the same.
    Not a refusal. See ADR-0005."""
    SELECTION_OVER = "选课已结束"
    """The selection period is over. The run stops: nothing more can be won."""
    UNRECOGNISED = "无法识别"
    """A reply we have no rule for, warned about once."""


# A course in one of these states is finished with, whether or not it was won.
_RESOLVING = frozenset(
    {Outcome.SELECTED, Outcome.ALREADY_TAKEN, Outcome.QUOTA_FULL},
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
    def session_lost(self) -> bool:
        return self.outcome is Outcome.SESSION_LOST

    @property
    def selection_over(self) -> bool:
        return self.outcome is Outcome.SELECTION_OVER


def _session_lost(name: str, error_code: str, response: dict[str, Any]) -> Reply:
    detail = error_code.removeprefix(SESSION_LOST_PREFIX)
    return Reply(
        course_name=name,
        outcome=Outcome.SESSION_LOST,
        error_code=error_code,
        response=response,
        message=f"{name}：登录已失效（{detail}）",
        status="登录失效",
    )


def _undelivered(name: str, error_code: str, response: dict[str, Any]) -> Reply:
    detail = error_code.removeprefix(TRANSPORT_ERROR_PREFIX)
    return Reply(
        course_name=name,
        outcome=Outcome.UNDELIVERED,
        error_code=error_code,
        response=response,
        message=f"{name} 的请求没有送达服务器（{detail}）",
        status=f"网络：{detail}",
    )


def _refused_with_status(name: str, error_code: str, response: dict[str, Any]) -> Reply:
    status = error_code.removeprefix(SERVER_ERROR_PREFIX)
    return Reply(
        course_name=name,
        outcome=Outcome.REFUSED,
        error_code=error_code,
        response=response,
        message=f"{name} 被拒绝，HTTP {status}",
        status=f"HTTP {status}",
    )


def read_reply(
    name: str,
    response: dict[str, Any],
) -> Reply:
    """Read one reply -- or one synthesised failure -- as a single Outcome.

    A transport failure never reached the academic system, while an HTTP status
    came from it; the two must not be confused.
    """
    error_code = str(response.get("errorCode", "unknown"))
    if error_code.startswith(TRANSPORT_ERROR_PREFIX):
        return _undelivered(name, error_code, response)
    if error_code.startswith(SERVER_ERROR_PREFIX):
        return _refused_with_status(name, error_code, response)
    if error_code.startswith((SESSION_LOST_PREFIX, UNAUTHORISED_PREFIX)):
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
    # Every code the server meaningfully processes is in the table below.
    return Reply(
        course_name=name,
        outcome=Outcome.UNRECOGNISED,
        error_code=error_code,
        response=response,
        message=f"{name} 的请求未被接受：{error_code}",
        status=f"无法识别：{error_code}",
    )


# errorCode -> (outcome, message template, dashboard label).
_KNOWN_CODES: dict[str, tuple[Outcome, str, str]] = {
    "success": (Outcome.SELECTED, "选上了 {name}", "选上"),
    "eywxt.save.msLimit.error": (
        Outcome.QUOTA_FULL,
        "{name} 有余量，但该类别的限额已用完",
        "类别限额已满",
    ),
    "eywxt.save.cantXkByCopy.error": (
        Outcome.ALREADY_TAKEN,
        "{name} 已经选过，跳过",
        "已选过",
    ),
    FULL_ERROR_CODE: (
        Outcome.NO_SEATS,
        "{name} 现在没有余量",
        "无余量",
    ),
    SELECTION_OVER_CODE: (
        Outcome.SELECTION_OVER,
        "{name}：教务系统说选课已结束",
        "选课已结束",
    ),
}

# The academic system's own refusals: the request arrived and was declined.
_KNOWN_CODES.update(
    {
        code: (
            Outcome.REFUSED,
            f"{{name}} 被拒绝：{label}",
            label,
        )
        for code, label in REFUSAL_LABELS.items()
    }
)
