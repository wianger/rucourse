"""Telling a phone what the chime tells the room."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, ClassVar, cast
from urllib.parse import unquote

import pytest
from rich.console import Console
from ruccourse.ledger import Ledger
from ruccourse.notify import Notifier
from ruccourse.outcome import REJECT_ERROR_CODES, read_reply
from ruccourse.reporting import RunReporter, summary_text
from ruccourse.runner import RunOutcome
from ruccourse.settings import CourseSettings
from ruccourse.ui import RunDashboard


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
    with caplog.at_level("WARNING", logger="ruccourse"):
        notifier.send("anything")
        # Longer than the notifier's own timeout: the warning follows it.
        notifier.wait(5.0)
    assert "Notification to 127.0.0.1:9 failed" in caplog.text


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
