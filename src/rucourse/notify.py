"""Tell the user by email what happened.

The whole point of a run is that nobody is at the terminal. Three messages
a night at most: a seat won, a run that could not sign itself back in, and the
summary. Nothing from a Payload, a cookie or a token ever goes in one --
course names, times and counts only, the same things the Round record keeps.
"""

from __future__ import annotations

import logging
import smtplib
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from email.message import EmailMessage
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .settings import CourseSettings

LOGGER = logging.getLogger("rucourse")

SUBJECT_PREFIX = "rucourse: "


@dataclass(frozen=True, slots=True)
class EmailRoute:
    """An SMTP account to send from, and an address to send to.

    Port 465 is implicit TLS, 587 is STARTTLS; the two are what mail
    providers offer, and which one is a fact about the provider, not a
    choice. For QQ Mail and 163 the password is the SMTP authorisation code,
    not the account password.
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

    def deliver(self, text: str) -> None:
        message = EmailMessage()
        message["From"] = self.user
        message["To"] = self.to
        message["Subject"] = SUBJECT_PREFIX + text.splitlines()[0]
        message.set_content(text)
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

    def send(self, text: str) -> None:
        if self.email is None:
            return
        thread = threading.Thread(target=self._deliver, args=(text,), daemon=True)
        self._threads.append(thread)
        thread.start()

    def wait(self, timeout: float | None = None) -> None:
        """Let what is in flight land -- at the end of a run, when there is
        nothing left to stall and the summary is the message that matters.
        One deadline for them all, since they run at once."""
        deadline = time.monotonic() + (timeout if timeout is not None else self.timeout)
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        self._threads = [t for t in self._threads if t.is_alive()]

    def _deliver(self, text: str) -> None:
        assert self.email is not None
        try:
            self.email.deliver(text)
        except (OSError, smtplib.SMTPException) as exc:
            # The message is a courtesy, not the run: one line, never a stop.
            LOGGER.warning("发往 %s 的邮件失败：%s", self.email.to, why_it_failed(exc))


def email_route(settings: CourseSettings) -> EmailRoute | None:
    """The route the settings describe, complete or not; None when no
    address is given, which is the setting that means "email me"."""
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
