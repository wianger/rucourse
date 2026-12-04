"""Telling a phone what the chime tells the room."""

from __future__ import annotations

import ssl
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, ClassVar, cast
from urllib.parse import unquote

import pytest
from pytest_httpx import HTTPXMock
from rich.console import Console
from rucourse.ledger import Ledger
from rucourse.notify import Notifier
from rucourse.outcome import REJECT_ERROR_CODES, read_reply
from rucourse.reporting import RunReporter, summary_text
from rucourse.runner import RunOutcome
from rucourse.settings import CourseSettings
from rucourse.ui import RunDashboard


class _Hits(BaseHTTPRequestHandler):
    seen: ClassVar[list[tuple[str, str, str]]] = []

    def do_GET(self) -> None:
        self._record("GET", "")

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        self._record("POST", self.rfile.read(length).decode("utf-8"))

    def _record(self, method: str, body: str) -> None:
        _Hits.seen.append((method, unquote(self.path), body))
        self.send_response(200)
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        del format, args


@pytest.fixture
def server() -> Any:
    _Hits.seen = []
    httpd = HTTPServer(("127.0.0.1", 0), _Hits)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


def test_a_url_with_the_placeholder_is_fetched_with_the_text_in_it(server: str) -> None:
    """Bark and ServerChan take the message in the URL."""
    notifier = Notifier(f"{server}/key/{{text}}")
    notifier.send("Won 经济学原理I07班")
    notifier.wait()
    assert _Hits.seen == [("GET", "/key/Won 经济学原理I07班", "")]


def test_a_url_without_it_gets_the_text_as_the_body(server: str) -> None:
    """ntfy and a plain webhook read the body."""
    notifier = Notifier(f"{server}/hook")
    notifier.send("Stopped: every course resolved")
    notifier.wait()
    assert _Hits.seen == [("POST", "/hook", "Stopped: every course resolved")]


def test_a_failed_notification_is_one_warning_and_not_a_stop(
    caplog: pytest.LogCaptureFixture,
) -> None:
    notifier = Notifier("http://127.0.0.1:9/nobody-listens", timeout=0.5)
    with caplog.at_level("WARNING", logger="rucourse"):
        notifier.send("anything")
        # Longer than the notifier's own timeout: the warning follows it.
        notifier.wait(5.0)
    assert "Notification to 127.0.0.1:9 failed" in caplog.text


def test_a_refused_notification_does_not_log_the_key(
    httpx_mock: HTTPXMock, caplog: pytest.LogCaptureFixture
) -> None:
    httpx_mock.add_response(status_code=400)
    notifier = Notifier("https://api.day.app/SECRET/{text}")
    with caplog.at_level("WARNING"):
        notifier.send("anything")
        notifier.wait()
    assert "Notification to api.day.app failed: HTTP 400" in caplog.text
    assert "SECRET" not in caplog.text


def test_an_empty_url_is_off_and_shows_only_a_host() -> None:
    assert Notifier("").enabled is False
    assert Notifier("https://api.day.app/SECRETKEY/{text}").host == "api.day.app"


class _Recording:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, text: str) -> None:
        self.sent.append(text)

    def wait(self, timeout: float | None = None) -> None:
        del timeout


class _Silent:
    def play(self) -> None:
        pass

    def stop(self) -> None:
        pass


def test_the_reporter_sends_the_three_messages_a_night_is_about() -> None:
    notifier = _Recording()
    reporter = RunReporter(
        settings=CourseSettings(),
        ledger=Ledger(),
        dashboard=RunDashboard(Console(), enabled=False),
        known_error_codes=REJECT_ERROR_CODES,
        player=cast(Any, _Silent()),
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
            wins=[],
            requests=120,
            elapsed=3725.0,
            record_file=None,
            reason="stop time reached",
        )
    )
    assert notifier.sent == [
        "Won 算法",
        "The session expired and could not be renewed.",
        "Stopped: stop time reached · 120 requests in 1h02m05s\nWon 算法\n"
        "Still wanted 编译原理",
    ]


def test_summary_text_leaves_out_what_there_is_none_of() -> None:
    text = summary_text(
        RunOutcome(
            selected=[],
            pending=[],
            per_course=[],
            wins=[],
            requests=0,
            elapsed=9.0,
            record_file=None,
        )
    )
    assert text == "Stopped: interrupted · 0 requests in 9s"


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
    notifier = Notifier(email=route)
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
    notifier = Notifier(email=route)
    notifier.send("Won 算法")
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


def test_both_routes_are_named_and_neither_secret_is(server: str) -> None:
    from rucourse.notify import EmailRoute

    notifier = Notifier(
        f"{server}/SECRET/{{text}}",
        email=EmailRoute("smtp.qq.com", 465, "me@qq.com", "authcode", "me@qq.com"),
    )
    assert notifier.destinations == [server.removeprefix("http://"), "me@qq.com"]
