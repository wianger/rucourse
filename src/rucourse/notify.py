"""Tell the user by email what happened.

Nothing from a Payload, a cookie or a token ever goes in a message: course
names, times and counts only.
"""

from __future__ import annotations

import logging
import smtplib
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from typing import TYPE_CHECKING

from .mail import Mail

if TYPE_CHECKING:
    from .settings import CourseSettings

LOGGER = logging.getLogger("rucourse")

SUBJECT_PREFIX = "rucourse: "


@dataclass(frozen=True, slots=True)
class EmailRoute:
    """An SMTP account to send from, and an address to send to.

    Port 465 is implicit TLS, anything else STARTTLS. For QQ Mail and 163 the
    password is the SMTP authorisation code, not the account password.
    """

    host: str
    port: int
    user: str
    password: str
    to: str

    @property
    def complete(self) -> bool:
        return all((self.host, self.user, self.password, self.to))

    @property
    def missing(self) -> list[str]:
        """Which settings a half-configured route still needs."""
        return [
            key
            for key, value in (
                ("smtp_host", self.host),
                ("smtp_user", self.user),
                ("smtp_password", self.password),
            )
            if not value
        ]

    def deliver(self, mail: Mail) -> None:
        message = EmailMessage()
        message["From"] = self.user
        message["To"] = self.to
        message["Subject"] = SUBJECT_PREFIX + mail.title
        # Plain text first: a client that cannot show the HTML shows this.
        message.set_content(mail.text())
        message.add_alternative(mail.html(datetime.now().astimezone()), subtype="html")
        # Without a context of its own, smtplib checks no certificate at all.
        tls = ssl.create_default_context()
        if self.port == 465:
            with smtplib.SMTP_SSL(
                self.host, self.port, timeout=SMTP_TIMEOUT, context=tls
            ) as smtp:
                smtp.login(self.user, self.password)
                smtp.send_message(message)
        else:
            with smtplib.SMTP(self.host, self.port, timeout=SMTP_TIMEOUT) as smtp:
                smtp.starttls(context=tls)
                smtp.login(self.user, self.password)
                smtp.send_message(message)


# Each SMTP step; the run waits for this much at the end, and no longer.
SMTP_TIMEOUT = 15


class Notifier:
    """Sends each message from a thread of its own and never waits for the
    answer: a notification that stalls a Round costs the seat it is about."""

    def __init__(
        self,
        email: EmailRoute | None = None,
        *,
        # As long as the slowest delivery may take: an email's SMTP timeout.
        timeout: float = 20.0,
    ) -> None:
        self.email = email if email is not None and email.complete else None
        self.timeout = timeout
        self._threads: list[threading.Thread] = []

    @classmethod
    def from_settings(cls, settings: CourseSettings) -> Notifier:
        return cls(email_route(settings))

    @property
    def enabled(self) -> bool:
        return self.email is not None

    def send(self, mail: Mail) -> None:
        if self.email is None:
            return
        thread = threading.Thread(target=self._deliver, args=(mail,), daemon=True)
        self._threads.append(thread)
        thread.start()

    def wait(self, timeout: float | None = None) -> None:
        """Let what is in flight land, under one shared deadline."""
        deadline = time.monotonic() + (timeout if timeout is not None else self.timeout)
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        self._threads = [t for t in self._threads if t.is_alive()]

    def _deliver(self, mail: Mail) -> None:
        assert self.email is not None
        try:
            self.email.deliver(mail)
        except (OSError, smtplib.SMTPException) as exc:
            # The message is a courtesy, not the run: one line, never a stop.
            LOGGER.warning("发往 %s 的邮件失败：%s", self.email.to, why_it_failed(exc))


def email_route(settings: CourseSettings) -> EmailRoute | None:
    """The route the settings describe, complete or not; None without an address."""
    if not settings.notify_email:
        return None
    return EmailRoute(
        host=settings.smtp_host,
        port=settings.smtp_port,
        user=settings.smtp_user,
        password=settings.smtp_password,
        to=settings.notify_email,
    )


def why_it_failed(exc: BaseException) -> str:
    """What went wrong sending mail, said as what to change."""
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return (
            "账号或密码不对。QQ 邮箱和 163 的 smtp_password 要填 SMTP 授权码，"
            "不是登录密码"
        )
    if isinstance(exc, socket.gaierror):
        return "找不到这个服务器，检查 smtp_host"
    if isinstance(exc, TimeoutError | ConnectionError):
        return "连不上服务器，检查 smtp_host 和 smtp_port，以及网络"
    if isinstance(exc, ssl.SSLError):
        return "加密连接失败，smtp_port 一般是 465（SSL）或 587（STARTTLS）"
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return "服务器不接受这个收件地址，检查 notify_email"
    return f"{type(exc).__name__}: {exc}"
