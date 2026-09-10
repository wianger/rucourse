from __future__ import annotations

import json
import sys
from io import StringIO
from typing import Any, cast

import pytest
from rich.console import Console
from ruccourse.collector import (
    CourseCollector,
    parse_selection_request,
    wait_until_finished_clicking,
)

SELECTION_URL = (
    "https://jw.ruc.edu.cn/resService/jwxtpt/v1/xsd/"
    "stuCourseCenterController/saveStuXkByRmdx?resourceCode=XSMH0303"
)
PAYLOAD = {"ktmc_name": "Algorithms", "jczy013id": "2024-2025-1"}
HEADERS = {"User-Agent": "ua", "TOKEN": "secret", "Cookie": "secret"}


def test_parse_ignores_unrelated_requests() -> None:
    assert parse_selection_request("https://jw.ruc.edu.cn/x", "{}", HEADERS) is None


def test_parse_ignores_requests_without_a_body() -> None:
    assert parse_selection_request(SELECTION_URL, None, HEADERS) is None


def test_parse_ignores_a_body_that_is_not_json() -> None:
    assert parse_selection_request(SELECTION_URL, "not json", HEADERS) is None
    assert parse_selection_request(SELECTION_URL, "[1, 2]", HEADERS) is None


def test_parse_returns_payload_and_allowlisted_headers() -> None:
    parsed = parse_selection_request(SELECTION_URL, json.dumps(PAYLOAD), HEADERS)
    assert parsed is not None
    payload, headers = parsed
    assert payload == PAYLOAD
    assert headers == {"User-Agent": "ua"}


def test_collector_reports_each_capture_as_it_happens() -> None:
    buffer = StringIO()
    collector = CourseCollector(console=Console(file=buffer, no_color=True))

    assert collector.offer(SELECTION_URL, json.dumps(PAYLOAD), HEADERS) is True
    assert collector.offer("https://jw.ruc.edu.cn/other", "{}", HEADERS) is False

    assert collector.payloads == [PAYLOAD]
    assert collector.headers == {"User-Agent": "ua"}
    assert "captured Algorithms" in buffer.getvalue()


def test_collector_keeps_one_entry_per_course() -> None:
    """A second click would otherwise cost that course double the request budget."""
    buffer = StringIO()
    collector = CourseCollector(console=Console(file=buffer, no_color=True))

    assert collector.offer(SELECTION_URL, json.dumps(PAYLOAD), HEADERS) is True
    assert collector.offer(SELECTION_URL, json.dumps(PAYLOAD), HEADERS) is True

    assert collector.payloads == [PAYLOAD]
    assert "already captured Algorithms" in buffer.getvalue()


async def test_it_waits_for_enter_when_a_terminal_is_attached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    prompted: list[str] = []

    def fake_input(prompt: str) -> str:
        prompted.append(prompt)
        return ""

    monkeypatch.setattr("builtins.input", fake_input)
    page = cast(Any, object())

    await wait_until_finished_clicking(page, Console())

    assert prompted == ["Press Enter when you are done..."]


async def test_it_waits_for_the_window_to_close_without_a_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`input()` reaches EOF at once with no terminal, which used to close the
    browser before a single course could be clicked and say only "Aborted."."""
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)

    class ClosablePage:
        def __init__(self) -> None:
            self.waited_for: list[tuple[str, float | None]] = []

        async def wait_for_event(
            self, event: str, timeout: float | None = None
        ) -> None:
            self.waited_for.append((event, timeout))

    page = ClosablePage()

    await wait_until_finished_clicking(cast(Any, page), Console())

    # No timeout: however long the clicking takes is how long it waits.
    assert page.waited_for == [("close", 0)]
