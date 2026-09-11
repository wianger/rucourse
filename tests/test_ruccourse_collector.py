from __future__ import annotations

import json
import sys
from io import StringIO
from typing import Any, cast

import pytest
from rich.console import Console
from ruccourse import collector as collector_module
from ruccourse.collector import (
    COURSE_CENTER_URL,
    SELECT_COURSE_PAGE_URL,
    SELECTION_PAGE_URL,
    CourseCollector,
    collect_courses_async,
    open_the_selection_page,
    parse_selection_request,
    select_course_url,
    wait_until_finished_clicking,
)
from ruccourse.paths import CoursePaths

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


class StubPage:
    """A page that remembers where it was sent, and where it ended up."""

    def __init__(self, *, lands: bool = True, knows: str | None = None) -> None:
        self.lands = lands
        # Only addresses containing this are accepted, when given.
        self.knows = knows
        self.went_to: list[str] = []
        self.url = ""

    async def goto(self, url: str, wait_until: str | None = None) -> None:
        del wait_until
        self.went_to.append(url)
        # A single-page application sends a route it does not know back to its
        # default, taking the address with it.
        accepted = self.lands and (self.knows is None or self.knows in url)
        self.url = url if accepted else COURSE_CENTER_URL + "#/"

    async def wait_for_timeout(self, milliseconds: float) -> None:
        del milliseconds


async def test_the_selection_page_is_opened_by_its_route() -> None:
    """It is a route in a single-page application, so it can simply be opened.

    The original tool clicks through the menu to reach it, which is the right
    path only on the menu it was written against.
    """
    page = StubPage()

    await open_the_selection_page(cast(Any, page), Console())

    assert page.went_to == [SELECTION_PAGE_URL]


async def test_a_route_that_bounces_leaves_the_index_up() -> None:
    """The route surviving in the address bar is what says it was accepted.

    Without that check the browser would sit on whatever the application
    decided to show instead, which is a page the user never asked for.
    """
    buffer = StringIO()
    page = StubPage(lands=False)

    await open_the_selection_page(cast(Any, page), Console(file=buffer))

    assert page.went_to == [SELECTION_PAGE_URL, COURSE_CENTER_URL]
    assert "would not open by itself" in buffer.getvalue()


PERIOD = {
    "ktmc_name": "Algorithms",
    "jczy013id": "2026-2027-1",
    "xkgl017id": "c13527600000WH",
    "xkgl019id": "c13527d40000WH",
}
DIRECT_URL = (
    SELECT_COURSE_PAGE_URL + "#/?wf=undefined&resCode=undefined&jczy013id=2026-2027-1"
    "&xkgl017id=c13527600000WH&xkgl019id=c13527d40000WH&language=zh"
)


def test_the_course_list_address_comes_from_a_captured_payload() -> None:
    assert select_course_url(PERIOD) == DIRECT_URL
    # A first collect has no payload, and a payload from another system has
    # no period ids: neither knows the address.
    assert select_course_url(None) is None
    assert select_course_url(PAYLOAD) is None


async def test_a_previous_capture_opens_the_course_list_directly() -> None:
    page = StubPage()

    await open_the_selection_page(cast(Any, page), Console(), previous=PERIOD)

    assert page.went_to == [DIRECT_URL]


async def test_a_stale_period_falls_back_to_the_selection_centre() -> None:
    """Last semester's ids address a page the system no longer has."""
    page = StubPage(knows=SELECTION_PAGE_URL)

    await open_the_selection_page(cast(Any, page), Console(), previous=PERIOD)

    assert page.went_to == [DIRECT_URL, SELECTION_PAGE_URL]


async def test_collect_opens_the_selection_page_from_the_last_capture(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The opener existed, with tests, and was never called: collect went to
    the index every time."""
    paths = CoursePaths.create(tmp_path)
    paths.ensure()
    paths.courses_file.write_text(json.dumps([PERIOD]), encoding="utf-8")
    opened: list[Any] = []

    async def fake_open(page: Any, console: Any, *, previous: Any = None) -> None:
        del page, console
        opened.append(previous)
        msg = "stop here"
        raise _StopCollectingError(msg)

    class _StopCollectingError(Exception):
        pass

    class FakeLogin:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def get_cookies(self, **_kwargs: Any) -> dict[str, str]:
            return {}

    class FakeContext:
        tracing = None

        def on(self, *_args: Any) -> None:
            pass

        async def new_page(self) -> Any:
            return object()

    class FakeBrowser:
        async def new_context(self, **_kwargs: Any) -> FakeContext:
            return FakeContext()

        async def close(self) -> None:
            pass

    async def fake_launch(*_args: Any) -> FakeBrowser:
        return FakeBrowser()

    class FakePlaywright:
        async def __aenter__(self) -> FakePlaywright:
            return self

        async def __aexit__(self, *_exc: Any) -> None:
            return None

    monkeypatch.setattr(collector_module, "LoginSession", FakeLogin)
    monkeypatch.setattr(collector_module, "_launch_browser", fake_launch)
    monkeypatch.setattr(collector_module, "async_playwright", FakePlaywright)
    monkeypatch.setattr(collector_module, "open_the_selection_page", fake_open)

    with pytest.raises(_StopCollectingError):
        await collect_courses_async(paths=paths)

    assert opened == [PERIOD]
