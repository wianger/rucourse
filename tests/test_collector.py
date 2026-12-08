import asyncio
import json
from typing import Any, cast

import pytest
from voices import RecordingVoice, SilentVoice

from rucourse import collector as collector_module
from rucourse.collector import (
    COURSE_CENTER_URL,
    SELECT_COURSE_PAGE_URL,
    SELECTION_PAGE_URL,
    CourseCollector,
    collect_courses_async,
    merged_list,
    open_the_selection_page,
    parse_selection_request,
    select_course_url,
    wait_until_finished_clicking,
)
from rucourse.paths import CoursePaths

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
    voice = RecordingVoice()
    collector = CourseCollector(voice=voice)

    collector.offer(SELECTION_URL, json.dumps(PAYLOAD), HEADERS)
    collector.offer("https://jw.ruc.edu.cn/other", "{}", HEADERS)

    assert collector.payloads == [PAYLOAD]
    assert collector.headers == {"User-Agent": "ua"}
    assert voice.names == [("Algorithms", False)]


def test_collector_keeps_one_entry_per_course() -> None:
    """A second click would otherwise cost that course double the request budget."""
    voice = RecordingVoice()
    collector = CourseCollector(voice=voice)

    collector.offer(SELECTION_URL, json.dumps(PAYLOAD), HEADERS)
    collector.offer(SELECTION_URL, json.dumps(PAYLOAD), HEADERS)

    assert collector.payloads == [PAYLOAD]
    assert voice.names == [("Algorithms", False), ("Algorithms", True)]


def test_a_course_already_on_file_is_not_collected_again() -> None:
    """Adding a fourth course must not mean re-clicking the first three; and
    clicking one of them anyway costs a request, not a doubled budget."""
    voice = RecordingVoice()
    collector = CourseCollector(voice=voice, known=[PAYLOAD])
    other = {**PAYLOAD, "ktmc_name": "Compilers"}

    collector.offer(SELECTION_URL, json.dumps(PAYLOAD), HEADERS)
    collector.offer(SELECTION_URL, json.dumps(other), HEADERS)

    assert collector.payloads == [other]
    assert voice.names == [("Algorithms", True), ("Compilers", False)]


OTHER = {**PAYLOAD, "ktmc_name": "Compilers"}
NEXT_TERM = {"ktmc_name": "Databases", "jczy013id": "2024-2025-2"}


def test_new_courses_join_the_saved_list_after_it() -> None:
    voice = RecordingVoice()
    saved = merged_list([PAYLOAD], [OTHER], replace=False, voice=voice)
    assert saved == [PAYLOAD, OTHER]
    assert "在原有的 1 门之后追加了 1 门" in voice.lines[-1]


def test_only_re_clicks_leaves_the_list_unchanged() -> None:
    voice = RecordingVoice()
    saved = merged_list([PAYLOAD], [], replace=False, voice=voice)
    assert saved == [PAYLOAD]
    assert "列表未改动" in voice.lines[-1]


def test_a_capture_for_another_semester_replaces_the_list() -> None:
    """The saved list is for a term that is over; keeping it would only trip
    the pre-flight's current-semester check."""
    voice = RecordingVoice()
    saved = merged_list([PAYLOAD], [NEXT_TERM], replace=False, voice=voice)
    assert saved == [NEXT_TERM]
    assert "新学期" in voice.lines[-1]


def test_replace_starts_afresh() -> None:
    voice = RecordingVoice()
    saved = merged_list([PAYLOAD], [OTHER], replace=True, voice=voice)
    assert saved == [OTHER]


async def test_closing_the_window_is_the_only_way_to_say_done(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The clicking happens in the browser, so its end is closing it. An Enter
    to press back in the terminal was a second step for the same fact -- and
    one that reached EOF at once when there was no terminal."""
    monkeypatch.setattr(collector_module, "POLL_SECONDS", 0.01)

    class Browser:
        connected = True

        def is_connected(self) -> bool:
            return self.connected

    class Context:
        browser = Browser()

    class Page:
        context = Context()
        closed = False

        def is_closed(self) -> bool:
            return self.closed

    page = Page()
    waiting = asyncio.ensure_future(wait_until_finished_clicking(cast(Any, page)))
    await asyncio.sleep(0.05)
    assert not waiting.done()
    page.closed = True
    await asyncio.wait_for(waiting, timeout=1)


async def test_a_window_closed_before_anyone_looked_still_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Closed while the selection page was still loading: the close event has
    already fired, so it is the state that is asked, not the event."""
    monkeypatch.setattr(collector_module, "POLL_SECONDS", 0.01)

    class Browser:
        def is_connected(self) -> bool:
            return False  # the whole window went, before we were listening

    class Context:
        browser = Browser()

    class Page:
        context = Context()

        def is_closed(self) -> bool:
            return False  # the page object never heard about it

    await asyncio.wait_for(wait_until_finished_clicking(cast(Any, Page())), timeout=1)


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

    await open_the_selection_page(cast(Any, page), SilentVoice())

    assert page.went_to == [SELECTION_PAGE_URL]


async def test_a_route_that_bounces_leaves_the_index_up() -> None:
    """The route surviving in the address bar is what says it was accepted.

    Without that check the browser would sit on whatever the application
    decided to show instead, which is a page the user never asked for.
    """
    voice = RecordingVoice()
    page = StubPage(lands=False)

    await open_the_selection_page(cast(Any, page), voice)

    assert page.went_to == [SELECTION_PAGE_URL, COURSE_CENTER_URL]
    assert any("没有自动打开" in line for line in voice.lines)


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

    await open_the_selection_page(cast(Any, page), SilentVoice(), previous=PERIOD)

    assert page.went_to == [DIRECT_URL]


async def test_a_stale_period_falls_back_to_the_selection_centre() -> None:
    """Last semester's ids address a page the system no longer has."""
    page = StubPage(knows=SELECTION_PAGE_URL)

    await open_the_selection_page(cast(Any, page), SilentVoice(), previous=PERIOD)

    assert page.went_to == [DIRECT_URL, SELECTION_PAGE_URL]


@pytest.mark.parametrize(
    ("saved", "replace", "opens"),
    [
        (json.dumps([PERIOD]), False, PERIOD),
        # A broken list is what --replace is for: it must not refuse to start.
        ("[{", True, None),
    ],
)
async def test_collect_opens_the_selection_page_from_the_last_capture(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
    saved: str,
    replace: bool,
    opens: Any,
) -> None:
    """The opener existed, with tests, and was never called: collect went to
    the index every time."""
    paths = CoursePaths.create(tmp_path)
    paths.ensure()
    paths.courses_file.write_text(saved, encoding="utf-8")
    opened: list[Any] = []

    async def fake_open(page: Any, voice: Any, *, previous: Any = None) -> None:
        del page, voice
        opened.append(previous)
        msg = "stop here"
        raise _StopCollectingError(msg)

    class _StopCollectingError(Exception):
        pass

    class FakeLogin:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def ensure_session(self, *_args: Any) -> dict[str, str]:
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
        await collect_courses_async(paths=paths, replace=replace)

    assert opened == [opens]


def test_a_capture_is_saved_owner_only_and_keeps_headers_it_did_not_get(
    tmp_path: Any,
) -> None:
    import stat
    import sys

    from rucourse.collector import save_capture

    paths = CoursePaths.create(tmp_path)
    save_capture(paths, [PERIOD], {"User-Agent": "ua", "Cookie": "secret"})
    assert json.loads(paths.courses_file.read_text(encoding="utf-8")) == [PERIOD]
    assert json.loads(paths.headers_file.read_text(encoding="utf-8")) == {
        "User-Agent": "ua"
    }

    save_capture(paths, [PERIOD, PERIOD], {})

    assert len(json.loads(paths.courses_file.read_text(encoding="utf-8"))) == 2
    assert json.loads(paths.headers_file.read_text(encoding="utf-8")) == {
        "User-Agent": "ua"
    }
    if sys.platform != "win32":
        for path in (paths.courses_file, paths.headers_file):
            assert stat.S_IMODE(path.stat().st_mode) == 0o600


async def test_a_browser_never_downloaded_says_how_to_get_it(tmp_path: Any) -> None:
    """Not Playwright's traceback: the same hint ruclogin gives at sign-in."""
    from playwright.async_api import Error as PlaywrightError
    from ruclogin.paths import LoginPaths
    from ruclogin.settings import LoginSettings, write_settings

    from rucourse.collector import _launch_browser

    paths = LoginPaths.create(tmp_path)
    write_settings(LoginSettings(browser="firefox"), paths)

    class Engine:
        async def launch(self, **_options: object) -> None:
            msg = "BrowserType.launch: Executable doesn't exist at /x/firefox"
            raise PlaywrightError(msg)

    class FakePlaywright:
        firefox = Engine()

    with pytest.raises(RuntimeError, match="playwright install firefox"):
        await _launch_browser(cast(Any, FakePlaywright()), paths)


def test_a_capture_trace_is_deleted_by_logout(tmp_path: Any) -> None:
    """It holds the session's cookies: nothing may keep it after a logout."""
    from ruclogin import LoginSession

    from rucourse.collector import collect_trace_path

    paths = CoursePaths.create(tmp_path)
    paths.ensure()
    trace = collect_trace_path(paths)
    trace.write_bytes(b"trace")

    LoginSession(paths=paths.login_paths).logout()

    assert not trace.exists()


def test_each_capture_is_announced_in_chinese() -> None:
    from io import StringIO

    from rich.console import Console

    out = StringIO()
    voice = collector_module.ConsoleCaptureVoice(Console(file=out, width=200))
    voice.captured("数学分析", again=False)
    voice.captured("数学分析", again=True)
    assert out.getvalue().splitlines() == ["  已抓取 数学分析", "  已经抓取过 数学分析"]
