"""Telling the user by email what happened."""

from __future__ import annotations

import ssl
from typing import Any, ClassVar

import pytest

from rucourse.mail import Mail, Section, Tone
from rucourse.notify import Notifier
from rucourse.settings import CourseSettings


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
                "body": message.get_body(("plain",)).get_content(),
                "html": message.get_body(("html",)).get_content(),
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
    notifier.send(Mail("已停止：每门课都有了结果", Tone.GOOD, body=("选上了 算法",)))
    notifier.wait()

    assert smtp.logins == [("me@qq.com", "authcode")]
    assert smtp.started_tls == 0  # 465 is implicit TLS
    [sent] = smtp.sent
    html = sent.pop("html")
    assert sent == {
        "host": "smtp.qq.com:465",
        "from": "me@qq.com",
        "to": "me@qq.com",
        "subject": "rucourse: 已停止：每门课都有了结果",
        "body": "已停止：每门课都有了结果\n\n选上了 算法\n",
    }
    assert "已停止：每门课都有了结果" in html


def test_port_587_starts_tls(smtp: type[_FakeSMTP]) -> None:
    from rucourse.notify import EmailRoute

    route = EmailRoute(
        host="smtp.163.com", port=587, user="u@163.com", password="p", to="u@163.com"
    )
    notifier = Notifier(route)
    notifier.send(Mail("选上了 算法", Tone.GOOD))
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
        notifier.send(Mail("anything"))
        notifier.wait(5.0)
    assert "发往 me@qq.com 的邮件失败" in caplog.text


def test_html_escapes_what_it_shows_and_keeps_every_part() -> None:
    """Course names come from the academic system; none is markup."""
    from datetime import datetime

    mail = Mail(
        "已停止：到了停止时间",
        Tone.GOOD,
        facts=(("选上", "1 门"),),
        sections=(Section("选上了", ("<b>算法</b>",), Tone.GOOD),),
        table=(("编译 & 原理", "12", "无余量 12"),),
    )
    html = mail.html(datetime(2026, 12, 5, 8, 0))
    assert "&lt;b&gt;算法&lt;/b&gt;" in html
    assert "<b>算法</b>" not in html
    assert "编译 &amp; 原理" in html
    assert "1 门" in html
    assert "rucourse · 2026-12-05 08:00" in html
    assert "prefers-color-scheme: dark" in html


def test_the_plain_text_part_says_everything_the_html_does() -> None:
    mail = Mail(
        "已停止：到了停止时间",
        facts=(("请求", "120 个"),),
        sections=(Section("还没选上", ("编译原理",)),),
        table=(("算法", "3", "选上 1，无余量 2"),),
    )
    assert mail.text() == (
        "已停止：到了停止时间\n\n请求：120 个\n\n还没选上：\n  编译原理\n\n"
        "每门课：\n  算法：3 个请求，选上 1，无余量 2\n"
    )
