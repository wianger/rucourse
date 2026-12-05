"""Tell a phone what happened.

The whole point of a run is that nobody is at the terminal. Two routes,
three messages a night
at most: a seat won, a run that could not sign itself back in, and the
summary. Nothing from a Payload, a cookie or a token ever goes in one --
course names, times and counts only, the same things the Round record keeps.
"""

from __future__ import annotations

import logging
import smtplib
import ssl
import threading
import time
from dataclasses import dataclass
from email.message import EmailMessage
from typing import TYPE_CHECKING
from urllib.parse import quote, urlsplit

import httpx

if TYPE_CHECKING:
    from .settings import CourseSettings

LOGGER = logging.getLogger("rucourse")

TEXT_PLACEHOLDER = "{text}"
"""Where the message goes in a URL that carries it -- Bark, ServerChan and
their kind take the text in the path or the query. A URL without it gets
the text as the body of a POST, which is what ntfy and a plain webhook read."""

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
        url: str = "",
        *,
        email: EmailRoute | None = None,
        # As long as the slowest delivery may take: an email's SMTP timeout.
        timeout: float = 20.0,
    ) -> None:
        self.url = url.strip()
        self.email = email if email is not None and email.complete else None
        self.timeout = timeout
        self._threads: list[threading.Thread] = []

    @classmethod
    def from_settings(cls, settings: CourseSettings) -> Notifier:
        return cls(settings.notify_url, email=email_route(settings))

    @property
    def enabled(self) -> bool:
        return bool(self.url) or self.email is not None

    @property
    def host(self) -> str:
        """Where messages go, without the key that is usually in the path."""
        return urlsplit(self.url).netloc

    @property
    def destinations(self) -> list[str]:
        """Each place a message goes, as `doctor` may print it."""
        places: list[str] = []
        if self.url:
            places.append(self.host)
        if self.email is not None:
            places.append(self.email.to)
        return places

    def send(self, text: str) -> None:
        if self.url:
            self._start(self._deliver_url, text)
        if self.email is not None:
            self._start(self._deliver_email, text)

    def wait(self, timeout: float | None = None) -> None:
        """Let what is in flight land -- at the end of a run, when there is
        nothing left to stall and the summary is the message that matters.
        One deadline for them all, since they run at once."""
        deadline = time.monotonic() + (timeout if timeout is not None else self.timeout)
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        self._threads = [t for t in self._threads if t.is_alive()]

    def _start(self, target: object, text: str) -> None:
        thread = threading.Thread(target=target, args=(text,), daemon=True)  # type: ignore[arg-type]
        self._threads.append(thread)
        thread.start()

    def _deliver_url(self, text: str) -> None:
        try:
            with httpx.Client(timeout=self.timeout, follow_redirects=True) as client:
                if TEXT_PLACEHOLDER in self.url:
                    response = client.get(
                        self.url.replace(TEXT_PLACEHOLDER, quote(text, safe=""))
                    )
                else:
                    response = client.post(
                        self.url,
                        content=text.encode("utf-8"),
                        headers={"Content-Type": "text/plain; charset=utf-8"},
                    )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            # The message is a courtesy, not the run: one line, never a stop.
            # Not the error's own text, which quotes the URL, key and all.
            reason = (
                f"HTTP {exc.response.status_code}"
                if isinstance(exc, httpx.HTTPStatusError)
                else type(exc).__name__
            )
            LOGGER.warning("发往 %s 的通知失败：%s", self.host, reason)

    def _deliver_email(self, text: str) -> None:
        assert self.email is not None
        try:
            self.email.deliver(text)
        except (OSError, smtplib.SMTPException) as exc:
            LOGGER.warning("发往 %s 的邮件失败：%s", self.email.to, exc)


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
