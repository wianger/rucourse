from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, cast

import typer
from playwright.async_api import Browser, Page, Playwright, Request, async_playwright
from playwright.async_api import Error as PlaywrightError
from rich.console import Console
from ruclogin import LoginSession
from ruclogin.paths import LoginPaths
from ruclogin.settings import load_settings as load_login_settings

from .client import filter_headers
from .course import Course
from .paths import CoursePaths


def _name(payload: Mapping[str, Any]) -> str:
    """A capture is not ranked yet, so it has no position to speak of."""
    return Course.from_payload(payload, 0).name


COURSE_CENTER_URL = "https://jw.ruc.edu.cn/Njw2017/index.html"
SAVE_ENDPOINT = "saveStuXkByRmdx"

# The way to the page where courses are selected: it is not a URL you can go
# to. The academic system is a single-page application, so the route is through
# its menu, and the last step opens the page in a tab of its own.
#
# By label, not by position. The original tool clicks the first item of the
# first section, which is only the right item on the menu it was written
# against -- on another account that lands somewhere else entirely, which is
# worse than not navigating at all.
SELECTION_LABELS = ("选课中心", "自主选课", "网上选课", "选课")
ENTER_LABELS = ("进入", "开始选课")
STEP_TIMEOUT_MS = 8_000


async def _click_first_match(page: Page, labels: Sequence[str]) -> bool:
    for label in labels:
        try:
            await page.get_by_text(label, exact=True).first.click(
                timeout=STEP_TIMEOUT_MS
            )
        except PlaywrightError:
            continue
        return True
    return False


async def open_the_selection_page(page: Page, console: Console) -> Page:
    """Click through to where courses are selected, and return the page to watch.

    The page it lands on is a tab of its own, which is why this returns one.
    That tab is also the only evidence the right thing was clicked, so it is
    what success is judged by: anything else puts the browser back on the index
    rather than leaving it somewhere the user never asked to be.
    """
    selection: Page | None = None
    try:
        if await _click_first_match(page, SELECTION_LABELS):
            async with page.context.expect_page(timeout=STEP_TIMEOUT_MS) as opened:
                await _click_first_match(page, ENTER_LABELS)
            selection = await opened.value
    except PlaywrightError:
        selection = None
    if selection is not None:
        with suppress(PlaywrightError):
            await selection.bring_to_front()
        return selection
    # Nothing matched, or the click opened no tab and so was probably not the
    # selection page. Put the browser back where it started.
    with suppress(PlaywrightError):
        await page.goto(COURSE_CENTER_URL, wait_until="domcontentloaded")
    console.print(
        "[dim]Could not find the way to the selection page, so you are back on "
        "the index. Navigate to it yourself; everything else works the "
        "same.[/dim]"
    )
    return page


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


@dataclass(slots=True)
class CourseCollector:
    """Accumulates the selection requests seen while the user clicks."""

    console: Console = field(default_factory=Console)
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
        if payload in self.payloads:
            # Clicking a course twice would otherwise store it twice, and the
            # runner would spend double the request budget on that one course.
            self.console.print(f"  already captured {_name(payload)}")
            return True
        self.payloads.append(payload)
        # Immediate feedback: without it you only learn a click was missed
        # after finishing, and have to redo the whole session.
        self.console.print(f"  [green]captured[/green] {_name(payload)}")
        return True


async def _launch_browser(
    playwright: Playwright,
    paths: LoginPaths,
    console: Console,
) -> Browser:
    """Honour the browser chosen for `ruclogin login`, falling back gracefully."""
    channel = load_login_settings(paths).browser
    if channel not in {"chrome", "msedge"}:
        return await playwright.chromium.launch(headless=False)
    try:
        return await playwright.chromium.launch(headless=False, channel=channel)
    except PlaywrightError:
        console.print(
            f"Browser channel {channel!r} is unavailable; "
            "falling back to Playwright's bundled Chromium."
        )
        return await playwright.chromium.launch(headless=False)


async def wait_until_finished_clicking(page: Page, console: Console) -> None:
    """Wait for the user to say they are done, however they can say it.

    With a terminal attached, that is Enter. Without one -- piped, launched
    from another tool, or run through a wrapper -- `input()` reaches EOF the
    instant it is called, which closed the browser before a single course could
    be clicked and reported it as nothing more than "Aborted." So when there is
    no terminal to prompt at, closing the browser window is the signal instead.
    """
    if sys.stdin.isatty():
        await asyncio.to_thread(input, "Press Enter when you are done...")
        return
    console.print(
        "[dim]No terminal attached, so there is nothing to press Enter on: "
        "close the browser window when you have clicked every course.[/dim]"
    )
    # No timeout. However long the clicking takes is how long this waits.
    await page.wait_for_event("close", timeout=0)


async def collect_courses_async(
    *,
    paths: CoursePaths | None = None,
    trace: bool = False,
) -> list[dict[str, Any]]:
    paths = paths or CoursePaths.create()
    paths.ensure()
    console = Console()
    login = LoginSession(paths=paths.login_paths)
    await login.get_cookies(cache=True, domain="jw")
    state_path = paths.login_paths.storage_state_path("jw")
    collector = CourseCollector(console=console)

    def on_request(request: Request) -> None:
        collector.offer(request.url, request.post_data, request.headers)

    async with async_playwright() as playwright:
        browser = await _launch_browser(playwright, paths.login_paths, console)
        context = await browser.new_context(storage_state=str(state_path))
        trace_path = paths.log_dir / "ruccourse-collect-trace.zip"
        if trace:
            await context.tracing.start(screenshots=True, snapshots=True, sources=True)
        context.on("request", on_request)
        page = await context.new_page()
        await page.goto(COURSE_CENTER_URL, wait_until="domcontentloaded")
        console.print(
            "[bold]Open the course selection page and click each course you want "
            "exactly once.[/bold]\n"
            "Every captured course is listed below as you click. Only the request "
            "payload and the headers needed to replay it are saved -- no "
            "credentials."
        )
        await wait_until_finished_clicking(page, console)
        # The window may already be gone -- that is one of the ways of saying
        # "done" -- so neither the trace nor the close may assume it is there.
        with suppress(PlaywrightError):
            if trace:
                await context.tracing.stop(path=str(trace_path))
                console.print(f"Playwright trace saved to {trace_path}")
            await browser.close()
    # Validate before writing: otherwise a run that captured nothing would
    # truncate an existing courses.json to [].
    if not collector.payloads:
        raise typer.BadParameter(
            "No course selection request was captured -- make sure you clicked the "
            f"selection button itself. Left unchanged: {paths.courses_file}"
        )
    with paths.courses_file.open("w", encoding="utf-8") as file:
        json.dump(collector.payloads, file, ensure_ascii=False, indent=2)
    with paths.headers_file.open("w", encoding="utf-8") as file:
        json.dump(collector.headers, file, ensure_ascii=False, indent=2)
    names = ", ".join(_name(payload) for payload in collector.payloads)
    console.print(f"Captured {len(collector.payloads)} course(s): {names}")
    return collector.payloads
