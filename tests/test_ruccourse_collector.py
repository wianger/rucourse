from __future__ import annotations

import json
import sys
from io import StringIO
from typing import Any, cast

import pytest
from playwright.async_api import Error as PlaywrightError
from rich.console import Console
from ruccourse.collector import (
    COURSE_CENTER_URL,
    ENTER_LABELS,
    SELECTION_LABELS,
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
    def __init__(self, page: StubPage, label: str) -> None:
        self.page = page
        self.label = label

    @property
    def first(self) -> StubLocator:
        return self

    async def click(self, timeout: float | None = None) -> None:
        del timeout
        if self.label not in self.page.labels:
            msg = "no such element"
            raise PlaywrightError(msg)
        self.page.clicked.append(self.label)


class StubContext:
    """Stands in for the browser context, which is what opens new tabs."""

    def __init__(self, *, opens: bool) -> None:
        self.opens = opens
        self.tab: StubPage | None = None

    def expect_page(self, timeout: float | None = None) -> StubPageWaiter:
        del timeout
        return StubPageWaiter(self)


class StubPageWaiter:
    """What Playwright hands back from `expect_page`: an async context manager
    whose `value` is the page that opened."""

    def __init__(self, context: StubContext) -> None:
        self.context = context
        self.value: Any = None

    async def __aenter__(self) -> StubPageWaiter:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        # Playwright waits on the way *out*, after the click inside the block.
        # So does this: the click really does happen before anything fails,
        # which is the whole shape of the bug being reproduced here.
        if not self.context.opens:
            msg = "nothing opened"
            raise PlaywrightError(msg)
        self.context.tab = StubPage(opens=False)
        self.value = _resolved(self.context.tab)


class StubPage:
    def __init__(
        self,
        *,
        labels: set[str] | None = None,
        opens: bool = True,
    ) -> None:
        self.clicked: list[str] = []
        self.labels: set[str] = labels if labels is not None else set()
        self.brought_to_front = False
        self.went_to: list[str] = []
        self.context = StubContext(opens=opens)

    def get_by_text(self, label: str, exact: bool = False) -> StubLocator:
        del exact
        return StubLocator(self, label)

    async def goto(self, url: str, wait_until: str | None = None) -> None:
        del wait_until
        self.went_to.append(url)

    async def bring_to_front(self) -> None:
        self.brought_to_front = True


def _resolved(value: object) -> Any:
    async def wait() -> object:
        return value

    return wait()


async def test_collect_clicks_through_to_the_selection_page() -> None:
    """It is not a URL you can go to: the route is through a menu."""
    page = StubPage(labels={SELECTION_LABELS[0], ENTER_LABELS[0]})

    landed = await open_the_selection_page(cast(Any, page), Console())

    assert page.clicked == [SELECTION_LABELS[0], ENTER_LABELS[0]]
    assert landed is not page, "the selection page opens in a tab of its own"
    tab = cast(Any, landed)
    assert tab.brought_to_front is True


async def test_a_menu_it_cannot_read_leaves_the_index_alone() -> None:
    """Menus differ between accounts, and a label that is not there is not an
    error -- it means the user clicks through themselves, as they always did."""
    buffer = StringIO()
    page = StubPage(labels=set())

    landed = await open_the_selection_page(cast(Any, page), Console(file=buffer))

    assert landed is page
    assert page.clicked == []
    assert "Navigate to it yourself" in buffer.getvalue()


async def test_clicking_something_that_opens_no_tab_puts_the_index_back() -> None:
    """The failure that prompted this: a label matched, the click went
    somewhere, and the user was left on a page they had not asked for.

    A new tab is the only evidence the right thing was clicked. Without one,
    the browser goes back to where it started rather than stranding anyone.
    """
    buffer = StringIO()
    page = StubPage(labels={SELECTION_LABELS[0]}, opens=False)

    landed = await open_the_selection_page(cast(Any, page), Console(file=buffer))

    assert landed is page
    # The click happened -- that is what left the user somewhere they did not
    # ask to be -- and the index is what puts them back.
    assert page.clicked == [SELECTION_LABELS[0]]
    assert page.went_to == [COURSE_CENTER_URL]
    assert "back on" in buffer.getvalue()
