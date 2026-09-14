from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

import typer
from playwright.async_api import Browser, Page, Playwright, Request, async_playwright
from playwright.async_api import Error as PlaywrightError
from ruclogin import ConsoleVoice, LoginSession, Voice
from ruclogin.paths import LoginPaths
from ruclogin.settings import load_settings as load_login_settings

from .client import filter_headers
from .course import SEMESTER_FIELD, Course
from .courses import load_courses
from .paths import CoursePaths


def _name(payload: Mapping[str, Any]) -> str:
    """A capture is not ranked yet, so it has no position to speak of."""
    return Course.from_payload(payload, 0).name


COURSE_CENTER_URL = "https://jw.ruc.edu.cn/Njw2017/index.html"
SAVE_ENDPOINT = "saveStuXkByRmdx"

# The academic system is a Vue single-page application, and the page where
# courses are selected is one of its routes. So it can simply be opened.
#
# The original tool clicks through the menu to reach it -- first section, first
# item, then a button -- which is the right path only on the menu it was
# written against. There is no need: the route is in the application's own
# config, as `student-choice-center`, resource code XSMH0303, the same code the
# selection request carries.
SELECTION_ROUTE = "#/student/student-choice-center/"
SELECTION_PAGE_URL = COURSE_CENTER_URL + SELECTION_ROUTE
# Better still is the course list itself: its own page, one level further in,
# addressed by the semester and the two ids of the selection period. Those
# ids change every period and are not known in advance -- but every captured
# payload carries all three, so a second collect can go straight there.
SELECT_COURSE_PAGE_URL = (
    "https://jw.ruc.edu.cn/Njw2017/student/student-choice-center/"
    "student-select-course.html"
)
SELECT_COURSE_ID_FIELDS = ("jczy013id", "xkgl017id", "xkgl019id")
# Long enough for the route to render, and to bounce back if it will not.
SETTLE_MS = 6_000


def select_course_url(payload: Mapping[str, Any] | None) -> str | None:
    """The course list's own address, from a payload that names the period."""
    if payload is None or not all(payload.get(key) for key in SELECT_COURSE_ID_FIELDS):
        return None
    ids = "&".join(f"{key}={payload[key]}" for key in SELECT_COURSE_ID_FIELDS)
    return (
        f"{SELECT_COURSE_PAGE_URL}#/?wf=undefined&resCode=undefined&{ids}&language=zh"
    )


async def open_the_selection_page(
    page: Page,
    voice: Voice,
    *,
    previous: Mapping[str, Any] | None = None,
) -> None:
    """Open the page where courses are selected -- the course list itself when
    a previous capture says where that is, the selection centre otherwise.

    The address surviving in the address bar is what says it was accepted: a
    single-page application sends an unknown route back to its default, taking
    the address with it. If that happens, the browser is left on the index
    rather than somewhere the user did not ask to be.
    """
    attempts = [
        (url, SELECT_COURSE_PAGE_URL)
        for url in [select_course_url(previous)]
        if url is not None
    ]
    attempts.append((SELECTION_PAGE_URL, SELECTION_ROUTE))
    for url, proof in attempts:
        try:
            await page.goto(url, wait_until="domcontentloaded")
            await page.wait_for_timeout(SETTLE_MS)
            if proof in page.url:
                return
        except PlaywrightError:
            continue
    with suppress(PlaywrightError):
        await page.goto(COURSE_CENTER_URL, wait_until="domcontentloaded")
    voice.say(
        "[dim]The selection page would not open by itself, so you are on the "
        "index. Navigate to it yourself; everything else works the same.[/dim]"
    )


def parse_selection_request(
    url: str,
    post_data: str | None,
    headers: Mapping[str, str],
) -> tuple[dict[str, Any], dict[str, str]] | None:
    """Extract (payload, headers) from a request, or None if it is not one.

    Split out from the Playwright callback so the matching and parsing rules
    can be tested without driving a browser.
    """
    if SAVE_ENDPOINT not in url or not post_data:
        return None
    try:
        body = cast(object, json.loads(post_data))
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    body_map = cast(Mapping[object, Any], body)
    payload = {str(key): value for key, value in body_map.items()}
    return payload, filter_headers(headers)


class CaptureVoice(Voice, Protocol):
    """A `Voice` that also hears each course as it is clicked."""

    def captured(self, name: str, *, again: bool) -> None:
        """One course clicked; *again* when it was already on the list."""
        ...


class ConsoleCaptureVoice(ConsoleVoice):
    def captured(self, name: str, *, again: bool) -> None:
        if again:
            self.say(f"  already captured {name}")
        else:
            self.say(f"  [green]captured[/green] {name}")


@dataclass(slots=True)
class CourseCollector:
    """Accumulates the selection requests seen while the user clicks.

    *known* is the list already on file: a click on one of those is reported
    as already captured and not collected again, so adding a fourth course
    does not mean re-clicking the first three -- and a re-click by mistake is
    only a real request, not a doubled request budget.
    """

    voice: CaptureVoice = field(default_factory=ConsoleCaptureVoice)
    known: list[dict[str, Any]] = field(default_factory=lambda: [])
    payloads: list[dict[str, Any]] = field(default_factory=lambda: [])
    headers: dict[str, str] = field(default_factory=lambda: {})

    def offer(
        self,
        url: str,
        post_data: str | None,
        headers: Mapping[str, str],
    ) -> bool:
        parsed = parse_selection_request(url, post_data, headers)
        if parsed is None:
            return False
        payload, allowed_headers = parsed
        self.headers = allowed_headers
        if payload in self.payloads or payload in self.known:
            # Clicking a course twice would otherwise store it twice, and the
            # runner would spend double the request budget on that one course.
            self.voice.captured(_name(payload), again=True)
            return True
        self.payloads.append(payload)
        # Immediate feedback: without it you only learn a click was missed
        # after finishing, and have to redo the whole session.
        self.voice.captured(_name(payload), again=False)
        return True


async def _launch_browser(
    playwright: Playwright,
    paths: LoginPaths,
    voice: Voice,
) -> Browser:
    """Honour the browser chosen for `ruclogin login`, falling back gracefully."""
    channel = load_login_settings(paths).browser
    if channel not in {"chrome", "msedge"}:
        return await playwright.chromium.launch(headless=False)
    try:
        return await playwright.chromium.launch(headless=False, channel=channel)
    except PlaywrightError:
        voice.say(
            f"Browser channel {channel!r} is unavailable; "
            "falling back to Playwright's bundled Chromium."
        )
        return await playwright.chromium.launch(headless=False)


POLL_SECONDS = 0.5


async def wait_until_finished_clicking(page: Page) -> None:
    """Closing the browser window is the one way of saying "done".

    The clicking happens in the browser, so its natural end is closing it;
    an Enter to press back in the terminal was a second step for the same
    fact -- and one that reached EOF at once when there was no terminal.
    The tab or the whole window, whichever goes first. No timeout: however
    long the clicking takes is how long this waits.

    Asked, not awaited as an event: a window closed before the event was
    listened for -- while the selection page was still loading, say -- has
    already fired it, and the listener would wait for ever.
    """
    while not page.is_closed() and _connected(page):  # noqa: ASYNC110 -- see above
        await asyncio.sleep(POLL_SECONDS)


def _connected(page: Page) -> bool:
    browser = page.context.browser
    return browser is None or browser.is_connected()


async def collect_courses_async(
    *,
    paths: CoursePaths | None = None,
    trace: bool = False,
    replace: bool = False,
    voice: CaptureVoice | None = None,
) -> list[dict[str, Any]]:
    """Capture courses and return the list as saved.

    New captures join the saved list, after it, unless *replace* -- or unless
    they are for another semester, in which case the saved list is for a
    term that is over and is replaced without being asked.
    """
    paths = paths or CoursePaths.create()
    paths.ensure()
    voice = voice or ConsoleCaptureVoice()
    login = LoginSession(paths=paths.login_paths, voice=voice)
    await login.ensure_session("jw")
    state_path = paths.login_paths.storage_state_path("jw")
    # A previous capture knows which selection period this is; a first one
    # can only get as far as the selection centre.
    previous = load_courses(paths)
    collector = CourseCollector(
        voice=voice, known=[] if replace else [c.payload for c in previous]
    )

    def on_request(request: Request) -> None:
        collector.offer(request.url, request.post_data, request.headers)

    async with async_playwright() as playwright:
        browser = await _launch_browser(playwright, paths.login_paths, voice)
        context = await browser.new_context(storage_state=str(state_path))
        trace_path = paths.log_dir / "ruccourse-collect-trace.zip"
        if trace:
            await context.tracing.start(screenshots=True, snapshots=True, sources=True)
        context.on("request", on_request)
        page = await context.new_page()
        await open_the_selection_page(
            page, voice, previous=previous[0].payload if previous else None
        )
        voice.say(
            "[bold]Click each course you want exactly once, then close the "
            "browser window.[/bold]\n"
            "Every captured course is listed below as you click. Only the request "
            "payload and the headers needed to replay it are saved -- no "
            "credentials."
        )
        await wait_until_finished_clicking(page)
        # The window may already be gone -- that is one of the ways of saying
        # "done" -- so neither the trace nor the close may assume it is there.
        with suppress(PlaywrightError):
            if trace:
                await context.tracing.stop(path=str(trace_path))
                voice.say(f"Playwright trace saved to {trace_path}")
            await browser.close()
    # Validate before writing: otherwise a run that captured nothing would
    # truncate an existing courses.json to [].
    if not collector.payloads and not collector.headers:
        raise typer.BadParameter(
            "No course selection request was captured -- make sure you clicked the "
            f"selection button itself. Left unchanged: {paths.courses_file}"
        )
    saved = merged_list(
        [c.payload for c in previous], collector.payloads, replace=replace, voice=voice
    )
    with paths.courses_file.open("w", encoding="utf-8") as file:
        json.dump(saved, file, ensure_ascii=False, indent=2)
    with paths.headers_file.open("w", encoding="utf-8") as file:
        json.dump(collector.headers, file, ensure_ascii=False, indent=2)
    return saved


def merged_list(
    previous: list[dict[str, Any]],
    captured: list[dict[str, Any]],
    *,
    replace: bool,
    voice: Voice,
) -> list[dict[str, Any]]:
    """The list to save, and a sentence about what happened to it."""
    names = ", ".join(_name(payload) for payload in captured)
    if not previous or replace:
        voice.say(f"Captured {len(captured)} course(s): {names}")
        return captured
    if not captured:
        voice.say(
            f"Nothing new: every course clicked was already on the list of "
            f"{len(previous)}. Left unchanged."
        )
        return previous
    if _semesters(captured) != _semesters(previous):
        # The saved list is for a term that is over; carrying it into this
        # one would only trip the pre-flight's mixed-semester check.
        voice.say(
            f"Captured {len(captured)} course(s) for a new semester: {names}. "
            f"The {len(previous)} from last time are replaced."
        )
        return captured
    voice.say(
        f"Added {len(captured)} course(s) after the {len(previous)} already "
        f"on the list: {names}"
    )
    return [*previous, *captured]


def _semesters(payloads: list[dict[str, Any]]) -> set[str]:
    return {str(payload.get(SEMESTER_FIELD) or "") for payload in payloads}
