from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, cast

import typer
from playwright.async_api import (
    Browser,
    BrowserType,
    Page,
    Playwright,
    Request,
    async_playwright,
)
from playwright.async_api import Error as PlaywrightError
from ruclogin import ConsoleVoice, LoginSession, Voice
from ruclogin.paths import LoginPaths
from ruclogin.settings import load_settings as load_login_settings

from .client import filter_headers
from .course import SEMESTER_FIELD, Course
from .courses import load_courses, save_headers
from .paths import CoursePaths, write_atomically


def _name(payload: Mapping[str, Any]) -> str:
    """A capture is not ranked yet, so it has no position to speak of."""
    return Course.from_payload(payload, 0).name


COURSE_CENTER_URL = "https://jw.ruc.edu.cn/Njw2017/index.html"
SAVE_ENDPOINT = "saveStuXkByRmdx"

# The selection centre is a route of the academic system's Vue app (resource
# code XSMH0303), so it can be opened directly instead of clicked through.
SELECTION_ROUTE = "#/student/student-choice-center/"
SELECTION_PAGE_URL = COURSE_CENTER_URL + SELECTION_ROUTE
# The course list itself is addressed by the semester and two period ids, which
# change every period; a previous capture carries all three.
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
    """Open the course list if a previous capture locates it, else the centre.

    A route was accepted if it survives in the address bar: the app sends an
    unknown route back to its default. Failing both, fall back to the index.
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
        "[dim]选课页面没有自动打开，现在在首页。请自己进入选课页面，其他照常。[/dim]"
    )


def parse_selection_request(
    url: str,
    post_data: str | None,
    headers: Mapping[str, str],
) -> tuple[dict[str, Any], dict[str, str]] | None:
    """Extract (payload, headers) from a request, or None if it is not one."""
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
            self.say(f"  已经抓取过 {name}")
        else:
            self.say(f"  [green]captured[/green] {name}")


@dataclass(slots=True)
class CourseCollector:
    """Accumulates the selection requests seen while the user clicks.

    *known* is the list already on file; clicks on those are not collected again.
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
            # A duplicate would double the request budget spent on one course.
            self.voice.captured(_name(payload), again=True)
            return True
        self.payloads.append(payload)
        self.voice.captured(_name(payload), again=False)
        return True


# Playwright's words when the browser it was installed for has not been
# downloaded yet; ruclogin's sign-in watches for the same.
_BROWSER_MISSING = "Executable doesn't exist"


async def _launch_browser(playwright: Playwright, paths: LoginPaths) -> Browser:
    """The Playwright browser chosen for `ruclogin login`."""
    name = load_login_settings(paths).browser
    engine: BrowserType = getattr(playwright, name)
    try:
        return await engine.launch(headless=False)
    except PlaywrightError as exc:
        if _BROWSER_MISSING in exc.message:
            msg = (
                f"没有找到 Playwright 的 {name} 浏览器。请先运行 "
                f"`playwright install {name}`"
                f"（在项目里用 `uv run playwright install {name}`）。"
            )
        else:
            msg = f"浏览器启动失败（{exc.message.splitlines()[0]}）"
        raise RuntimeError(msg) from None


def collect_trace_path(paths: CoursePaths) -> Path:
    """A new file per capture, beside the sign-in's traces.

    It has the session's cookies in it, so it goes where `ruclogin logout`
    deletes traces, rather than somewhere nothing ever clears.
    """
    return paths.login_paths.trace_path("rucourse-collect-trace")


POLL_SECONDS = 0.5


async def wait_until_finished_clicking(page: Page) -> None:
    """Wait, without timeout, until the tab or browser window is closed.

    Polled, not awaited as an event: a window closed before the listener was
    attached would already have fired it, and the wait would never end.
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

    New captures are appended to the saved list, unless *replace* or they are
    for another semester, in which case they replace it.
    """
    paths = paths or CoursePaths.create()
    paths.ensure()
    voice = voice or ConsoleCaptureVoice()
    login = LoginSession(paths=paths.login_paths, voice=voice)
    await login.ensure_session("jw")
    state_path = paths.login_paths.storage_state_path("jw")
    previous = load_courses(paths)
    collector = CourseCollector(
        voice=voice, known=[] if replace else [c.payload for c in previous]
    )

    def on_request(request: Request) -> None:
        collector.offer(request.url, request.post_data, request.headers)

    async with async_playwright() as playwright:
        browser = await _launch_browser(playwright, paths.login_paths)
        context = await browser.new_context(storage_state=str(state_path))
        trace_path = collect_trace_path(paths)
        if trace:
            await context.tracing.start(screenshots=True, snapshots=True, sources=True)
        context.on("request", on_request)
        page = await context.new_page()
        await open_the_selection_page(
            page, voice, previous=previous[0].payload if previous else None
        )
        voice.say(
            "[bold]把想选的课各点一次，然后关闭浏览器窗口。[/bold]\n"
            "每抓到一门课都会在下面列出。只保存选课请求和需要的请求头，不保存账号密码。"
        )
        await wait_until_finished_clicking(page)
        # The window may already be gone.
        with suppress(PlaywrightError):
            if trace:
                await context.tracing.stop(path=str(trace_path))
                voice.say(f"Playwright 跟踪记录已保存到 {trace_path}")
            await browser.close()
    # Validate before writing: otherwise a run that captured nothing would
    # truncate an existing courses.json to [].
    if not collector.payloads and not collector.headers:
        raise typer.BadParameter(
            f"没有抓到选课请求，请确认点的是选课按钮本身。未改动：{paths.courses_file}"
        )
    saved = merged_list(
        [c.payload for c in previous], collector.payloads, replace=replace, voice=voice
    )
    save_capture(paths, saved, collector.headers)
    return saved


def save_capture(
    paths: CoursePaths, payloads: list[dict[str, Any]], headers: dict[str, str]
) -> None:
    """Write both files whole and owner-only, or leave each as it was.

    No headers this time keeps the last ones: an empty file would send every
    request with none of them.
    """
    paths.ensure()
    write_atomically(
        paths.courses_file, json.dumps(payloads, ensure_ascii=False, indent=2)
    )
    if headers:
        save_headers(paths, headers)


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
        voice.say(f"抓取了 {len(captured)} 门课：{names}")
        return captured
    if not captured:
        voice.say(f"没有新课：点的课都已在原有的 {len(previous)} 门里，列表未改动。")
        return previous
    if _semesters(captured) != _semesters(previous):
        # The saved list is for a past term; mixing would fail pre-flight.
        voice.say(
            f"抓取了新学期的 {len(captured)} 门课：{names}。"
            f"上次的 {len(previous)} 门已被替换。"
        )
        return captured
    voice.say(f"在原有的 {len(previous)} 门之后追加了 {len(captured)} 门：{names}")
    return [*previous, *captured]


def _semesters(payloads: list[dict[str, Any]]) -> set[str]:
    return {str(payload.get(SEMESTER_FIELD) or "") for payload in payloads}
