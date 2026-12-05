"""Telling the user by email what happened."""

from __future__ import annotations

import ssl
from typing import Any, ClassVar, cast

import pytest
from rich.console import Console

from rucourse.ledger import Ledger
from rucourse.notify import Notifier
from rucourse.outcome import read_reply
from rucourse.reporting import RunReporter, summary_text
from rucourse.runner import RunOutcome
from rucourse.settings import CourseSettings
from rucourse.ui import RunDashboard


class _Recording:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, text: str) -> None:
        self.sent.append(text)

    def wait(self, timeout: float | None = None) -> None:
        del timeout


def test_the_reporter_sends_the_three_messages_a_night_is_about() -> None:
    notifier = _Recording()
    reporter = RunReporter(
        ledger=Ledger(),
        dashboard=RunDashboard(Console(), enabled=False),
        notifier=cast(Any, notifier),
    )
    reporter.announce(
        read_reply("算法", {"errorCode": "success"}), removed=True, won=True
    )
    reporter.announce(
        read_reply("算法", {"errorCode": "eywxt.save.stuLimit.error"}),
        removed=True,
        won=False,
    )
    reporter.alarm("The session expired and could not be renewed.")
    reporter.summary(
        RunOutcome(
            selected=["算法"],
            pending=["编译原理"],
            per_course=[],
            requests=120,
            elapsed=3725.0,
            reason="到了停止时间",
        )
    )
    assert notifier.sent == [
        "选上了 算法",
        "The session expired and could not be renewed.",
        "已停止：到了停止时间 · 1 小时 02 分 内发出 120 个请求\n选上了 算法\n"
        "还没选上 编译原理",
    ]


def test_summary_text_leaves_out_what_there_is_none_of() -> None:
    text = summary_text(
        RunOutcome(
            selected=[],
            pending=[],
            per_course=[],
            requests=0,
            elapsed=9.0,
        )
    )
    assert text == "已停止：被中断 · 9 秒 内发出 0 个请求"


class _FakeSMTP:
    """Records what would have gone over the wire; nothing is connected."""

    sent: ClassVar[list[dict[str, str]]] = []
    logins: ClassVar[list[tuple[str, str]]] = []
    started_tls: ClassVar[int] = 0

    def __init__(
        self,
        host: str,
        port: int,
        timeout: float = 0,
        context: ssl.SSLContext | None = None,
    ) -> None:
        del timeout
        self.tls = context
        _FakeSMTP.sent.append({"host": f"{host}:{port}"})

    def __enter__(self) -> _FakeSMTP:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def starttls(self, context: ssl.SSLContext) -> None:
        self.tls = context
        _FakeSMTP.started_tls += 1

    def login(self, user: str, password: str) -> None:
        assert self.tls is not None, "the password would go in the clear"
        assert self.tls.verify_mode is ssl.CERT_REQUIRED
        _FakeSMTP.logins.append((user, password))

    def send_message(self, message: Any) -> None:
        _FakeSMTP.sent[-1].update(
            {
                "from": message["From"],
                "to": message["To"],
                "subject": message["Subject"],
                "body": message.get_content(),
            }
        )


@pytest.fixture
def smtp(monkeypatch: pytest.MonkeyPatch) -> type[_FakeSMTP]:
    import smtplib

    _FakeSMTP.sent, _FakeSMTP.logins, _FakeSMTP.started_tls = [], [], 0
    monkeypatch.setattr(smtplib, "SMTP_SSL", _FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP", _FakeSMTP)
    return _FakeSMTP


def test_email_goes_from_the_account_to_the_address_with_the_first_line_as_subject(
    smtp: type[_FakeSMTP],
) -> None:
    from rucourse.notify import EmailRoute

    route = EmailRoute(
        host="smtp.qq.com",
        port=465,
        user="me@qq.com",
        password="authcode",
        to="me@qq.com",
    )
    notifier = Notifier(route)
    notifier.send("Stopped: every course resolved\nWon 算法")
    notifier.wait()

    assert smtp.logins == [("me@qq.com", "authcode")]
    assert smtp.started_tls == 0  # 465 is implicit TLS
    assert smtp.sent == [
        {
            "host": "smtp.qq.com:465",
            "from": "me@qq.com",
            "to": "me@qq.com",
            "subject": "rucourse: Stopped: every course resolved",
            "body": "Stopped: every course resolved\nWon 算法\n",
        }
    ]


def test_port_587_starts_tls(smtp: type[_FakeSMTP]) -> None:
    from rucourse.notify import EmailRoute

    route = EmailRoute(
        host="smtp.163.com", port=587, user="u@163.com", password="p", to="u@163.com"
    )
    notifier = Notifier(route)
    notifier.send("选上了 算法")
    notifier.wait()
    assert smtp.started_tls == 1


def test_a_half_configured_email_route_sends_nothing_and_says_what_is_missing() -> None:
    from rucourse.notify import email_route

    settings = CourseSettings(notify_email="me@qq.com", smtp_host="smtp.qq.com")
    route = email_route(settings)
    assert route is not None
    assert route.complete is False
    assert route.missing == ["smtp_user", "smtp_password"]
    assert Notifier.from_settings(settings).enabled is False


def test_no_address_is_off_and_a_failure_is_one_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import smtplib

    from rucourse.notify import EmailRoute

    assert Notifier().enabled is False

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise smtplib.SMTPAuthenticationError(535, b"bad auth code")

    monkeypatch.setattr(smtplib, "SMTP_SSL", refuse)
    notifier = Notifier(EmailRoute("smtp.qq.com", 465, "me@qq.com", "x", "me@qq.com"))
    with caplog.at_level("WARNING", logger="rucourse"):
        notifier.send("anything")
        notifier.wait(5.0)
    assert "发往 me@qq.com 的邮件失败" in caplog.text
