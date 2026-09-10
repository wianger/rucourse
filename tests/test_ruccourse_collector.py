from __future__ import annotations

import json
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from io import StringIO
from types import SimpleNamespace
from typing import Any, cast

import pytest
from playwright.async_api import Error as PlaywrightError
from rich.console import Console
from ruccourse.collector import (
    MENU_STEPS,
    CourseCollector,
    open_the_selection_page,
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


class StubLocator:
    def __init__(self, page: StubPage, selector: str) -> None:
        self.page = page
        self.selector = selector

    @property
    def first(self) -> StubLocator:
        return self

    async def click(self, timeout: float | None = None) -> None:
        del timeout
        if self.selector in self.page.missing:
            msg = "no such element"
            raise PlaywrightError(msg)
        self.page.clicked.append(self.selector)


class StubContext:
    """Stands in for the browser context, which is what opens new tabs."""

    def __init__(self, *, opens: bool) -> None:
        self.opens = opens
        self.tab: StubPage | None = None

    @asynccontextmanager
    async def expect_page(self, timeout: float | None = None) -> AsyncIterator[Any]:
        del timeout
        if not self.opens:
            msg = "nothing opened"
            raise PlaywrightError(msg)
        self.tab = StubPage(opens=False)
        yield SimpleNamespace(value=_resolved(self.tab))


class StubPage:
    def __init__(
        self,
        *,
        missing: set[str] | None = None,
        opens: bool = True,
    ) -> None:
        self.clicked: list[str] = []
        self.missing = missing or set()
        self.brought_to_front = False
        self.context = StubContext(opens=opens)

    def locator(self, selector: str) -> StubLocator:
        return StubLocator(self, selector)

    async def bring_to_front(self) -> None:
        self.brought_to_front = True


def _resolved(value: object) -> Any:
    async def wait() -> object:
        return value

    return wait()


async def test_collect_clicks_through_to_the_selection_page() -> None:
    """It is not a URL you can go to: the route is three clicks through a menu."""
    page = StubPage()

    landed = await open_the_selection_page(cast(Any, page), Console())

    assert len(page.clicked) == 3
    assert landed is not page, "the selection page opens in a tab of its own"
    assert landed.brought_to_front is True  # pyright: ignore[reportAttributeAccessIssue]


async def test_a_moved_menu_leaves_the_user_where_they_were() -> None:
    """These are positions in a menu, and menus move.

    Failing to find one is not an error -- it means the browser stops on the
    index and the user clicks through themselves, which is what they did
    before any of this existed.
    """
    buffer = StringIO()
    page = StubPage(missing={MENU_STEPS[1]})

    landed = await open_the_selection_page(cast(Any, page), Console(file=buffer))

    assert landed is page
    assert "Navigate to it yourself" in buffer.getvalue()
