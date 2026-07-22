from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Iterable, Mapping
from contextlib import suppress
from datetime import datetime, timedelta
from timeit import default_timer as timer
from typing import Any, cast

from rich.console import Console
from ruclogin import (
    LoginSession,
    check_cookies_async,
    code2semester,
    gen_semester_codes,
)

from .client import CourseClient
from .models import (
    REJECT_ERROR_CODES,
    SelectionResult,
    course_name,
    filter_headers,
    semester_code,
)
from .paths import CoursePaths
from .player import Player
from .settings import CourseSettings, load_settings
from .stats import RunStats
from .ui import RunDashboard, format_duration

LOGGER = logging.getLogger("ruccourse")


class RateLimiter:
    def __init__(self, rate: float) -> None:
        self.rate = max(rate, 0.001)
        self._next_at = timer()

    def set_rate(self, rate: float) -> None:
        self.rate = max(rate, 0.001)

    async def wait(self) -> None:
        now = timer()
        if self._next_at > now:
            await asyncio.sleep(self._next_at - now)
        self._next_at = max(self._next_at, timer()) + 1 / self.rate


class CourseRunner:
    def __init__(
        self,
        *,
        paths: CoursePaths | None = None,
        settings: CourseSettings | None = None,
        dashboard: RunDashboard | None = None,
    ) -> None:
        self.paths = paths or CoursePaths.create()
        self.paths.ensure()
        self.settings = settings or load_settings(self.paths)
        self.reject_codes = set(REJECT_ERROR_CODES)
        self.stats = RunStats()
        self.selected: list[str] = []
        self.pending: list[dict[str, Any]] = []
        # Always a real object; a disabled one renders nothing.
        self.dashboard = dashboard or RunDashboard(Console(), enabled=False)
        self.idle_until: datetime | None = None
        self.idle = False
        self.limiter = RateLimiter(self.settings.requests_per_second)
        self.login_session = LoginSession(paths=self.paths.login_paths)
        self.player = Player(self.paths.package_ring_file, silent=self.settings.silent)

    def load_courses(self) -> list[dict[str, Any]]:
        if not self.paths.courses_file.exists():
            return []
        with self.paths.courses_file.open("r", encoding="utf-8") as file:
            data = cast(object, json.load(file))
        if not isinstance(data, list):
            msg = (
                "Malformed course list (expected a JSON array): "
                f"{self.paths.courses_file}"
            )
            raise ValueError(msg)
        items = cast(list[object], data)
        return [
            dict(cast(Mapping[str, Any], item).items())
            for item in items
            if isinstance(item, dict)
        ]

    def load_headers(self) -> dict[str, str]:
        if not self.paths.headers_file.exists():
            LOGGER.warning(
                "No headers.json found; falling back to a default User-Agent."
            )
            return {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
                )
            }
        with self.paths.headers_file.open("r", encoding="utf-8") as file:
            data = cast(object, json.load(file))
        if not isinstance(data, dict):
            return {}
        header_map = cast(Mapping[object, object], data)
        return filter_headers(
            {str(key): str(value) for key, value in header_map.items()}
        )

    @staticmethod
    def _semester_label(payload: dict[str, Any]) -> str:
        """Render the semester, tolerating a hand-written or stale course file."""
        code = semester_code(payload)
        try:
            return code2semester(code)
        except IndexError, ValueError:
            LOGGER.warning("Course payload has no usable semester code (jczy013id).")
            return code or "<unknown>"

    def validate_settings(self) -> None:
        if self.settings.requests_per_second > self.settings.request_speed_hard_limit:
            msg = (
                f"requests_per_second={self.settings.requests_per_second} exceeds "
                f"request_speed_hard_limit={self.settings.request_speed_hard_limit}; "
                "refusing to start."
            )
            raise ValueError(msg)

    async def check(self) -> str:
        """Preflight everything a run needs, without signing in or requesting."""
        courses = self.load_courses()
        if not courses:
            msg = f"Course list is empty: {self.paths.courses_file}"
            raise ValueError(msg)
        headers = self.load_headers()
        if not headers:
            msg = f"Headers file is empty or malformed: {self.paths.headers_file}"
            raise ValueError(msg)
        self._check_payloads(courses)
        cookies = await self.login_session.get_cookies(
            cache=True, domain="jw", interactive=False
        )
        message = await check_cookies_async(cookies, "jw") if cookies else None
        if not message:
            msg = (
                "Not authenticated against the academic system; "
                "run `ruclogin login` first."
            )
            raise RuntimeError(msg)
        return message

    def _check_payloads(self, courses: list[dict[str, Any]]) -> None:
        """A stale courses.json passes a cookie check and then fails all night."""
        missing = [
            index
            for index, payload in enumerate(courses, start=1)
            if not payload.get("ktmc_name") or not semester_code(payload)
        ]
        if missing:
            msg = (
                f"Course entries {missing} are missing ktmc_name or jczy013id; "
                "re-run `ruccourse collect`."
            )
            raise ValueError(msg)
        codes = {semester_code(payload) for payload in courses}
        if len(codes) > 1:
            msg = (
                f"Course list mixes semesters ({', '.join(sorted(codes))}); "
                "re-run `ruccourse collect`."
            )
            raise ValueError(msg)
        current = gen_semester_codes().split(",")
        code = codes.pop()
        if code not in current:
            LOGGER.warning(
                "Course list is for %s, which is not a current semester code.",
                code,
            )

    async def run(self, *, warmup: bool = False) -> None:
        self.validate_settings()
        courses = self.load_courses()
        headers = self.load_headers()
        if not courses:
            msg = "Course list is empty; run `ruccourse collect` first."
            raise ValueError(msg)
        self.pending = courses
        semester = self._semester_label(courses[0])
        LOGGER.info(
            "Starting: %s, %s course(s) at %.1f req/s (max %s in flight)",
            semester,
            len(courses),
            self.settings.requests_per_second,
            self.settings.max_concurrent_requests,
        )
        for payload in courses:
            LOGGER.info("Target course: %s", course_name(payload))
        LOGGER.info("Config: %s", self.paths.config_file)
        LOGGER.info("Log:    %s", self.paths.log_file)
        cookies = await self.login_session.get_cookies(cache=True, domain="jw")
        stop_signal = asyncio.Event()
        start = timer()
        self.stats.reset_interval([course_name(payload) for payload in courses])
        try:
            with self.dashboard:
                async with (
                    CourseClient(
                        cookies=cookies,
                        headers=headers,
                        settings=self.settings,
                    ) as client,
                    asyncio.TaskGroup() as task_group,
                ):
                    task_group.create_task(
                        self._log_loop(stop_signal, courses, started_at=start)
                    )
                    await self._request_loop(
                        client,
                        courses,
                        warmup=warmup,
                        started_at=start,
                        stop_signal=stop_signal,
                    )
                    stop_signal.set()
        finally:
            stop_signal.set()
            self.player.stop()
            # In the finally block so an interrupted run still reports where it
            # got to -- that is exactly when the user most wants to know.
            self._log_summary(timer() - start)

    def _log_summary(self, elapsed: float) -> None:
        LOGGER.info(
            "Stopped after %s requests in %s",
            self.stats.total_requests,
            format_duration(elapsed),
        )
        if self.selected:
            LOGGER.info("Selected: %s", ", ".join(self.selected))
        remaining = [course_name(payload) for payload in self.pending]
        if remaining:
            LOGGER.info("Still unselected: %s", ", ".join(remaining))

    async def _request_loop(
        self,
        client: CourseClient,
        courses: list[dict[str, Any]],
        *,
        warmup: bool,
        started_at: float,
        stop_signal: asyncio.Event,
    ) -> None:
        # Requests go out as background tasks. Awaiting client.select() inline
        # would cap throughput at one round trip (a 300ms RTT means ~3 req/s), so
        # the configured rate could never be reached. The limiter paces launches;
        # the semaphore bounds how many requests are in flight.
        inflight: set[asyncio.Task[None]] = set()
        slots = asyncio.Semaphore(self.settings.max_concurrent_requests)
        index = 0
        try:
            while courses:
                if self._should_apply_gap(warmup=warmup, started_at=started_at):
                    wait_seconds = self._wait_seconds()
                    if self._should_wait(wait_seconds):
                        await self._drain(inflight)
                        await self._wait_with_cookie_refresh(wait_seconds, client)
                        self.stats.reset_interval(
                            [course_name(payload) for payload in courses]
                        )
                        if not courses:
                            break
                await self.limiter.wait()
                await slots.acquire()
                if not courses:
                    slots.release()
                    break
                index %= len(courses)
                payload = courses[index]
                index += 1
                task = asyncio.create_task(
                    self._dispatch(client, payload, courses, slots)
                )
                inflight.add(task)
                task.add_done_callback(inflight.discard)
        finally:
            await self._drain(inflight)
        LOGGER.info("All courses resolved")
        stop_signal.set()

    async def _dispatch(
        self,
        client: CourseClient,
        payload: dict[str, Any],
        courses: list[dict[str, Any]],
        slots: asyncio.Semaphore,
    ) -> None:
        try:
            result = await client.select(payload)
            self._handle_result(result, payload, courses)
        except Exception:
            LOGGER.exception(
                "Unexpected error while requesting %s", course_name(payload)
            )
        finally:
            slots.release()

    @staticmethod
    async def _drain(inflight: set[asyncio.Task[None]]) -> None:
        if inflight:
            await asyncio.gather(*list(inflight), return_exceptions=True)

    def _handle_result(
        self,
        result: SelectionResult,
        payload: dict[str, Any],
        courses: list[dict[str, Any]],
    ) -> None:
        self.stats.record(result)
        if result.error_code not in self.reject_codes and result.rejected:
            self.reject_codes.add(result.error_code)
            LOGGER.warning(
                "Unknown errorCode %r; counting it as a server-side rejection.",
                result.error_code,
            )
        if not result.terminal:
            return
        # Several requests for one course can be in flight at once; only the one
        # that actually removes it from the list announces the outcome.
        try:
            courses.remove(payload)
        except ValueError:
            return
        LOGGER.info(result.message)
        if result.selected:
            self.selected.append(result.course_name)
            self.player.play()

    async def _log_loop(
        self,
        stop_signal: asyncio.Event,
        courses: Iterable[dict[str, Any]],
        *,
        started_at: float,
    ) -> None:
        # The dashboard wants a quick tick for its countdown and spinner; the
        # numbers and the rate controller only need log_interval_seconds.
        tick = min(self.settings.log_interval_seconds, 0.5)
        since_report = 0.0
        while not stop_signal.is_set():
            # Wake early when the run ends instead of sleeping out the interval.
            with suppress(TimeoutError):
                await asyncio.wait_for(stop_signal.wait(), timeout=tick)
            if stop_signal.is_set():
                return
            course_list = list(courses)
            self.dashboard.update(
                stats=self.stats,
                courses=course_list,
                elapsed=timer() - started_at,
                rate=self.limiter.rate,
                idle_until=self.idle_until,
            )
            since_report += tick
            if since_report < self.settings.log_interval_seconds or self.idle:
                # Between rounds nothing is sent, and a "0.00 req/s" line every
                # interval would bury the run in hundreds of useless entries.
                continue
            since_report = 0.0
            self._report(len(course_list))

    def _report(self, course_count: int) -> None:
        reqs, true_reqs, reject_ratio, worst_reqs = self.stats.rates()
        threshold = (
            self.settings.reject_warning_threshold
            * self.settings.requests_per_second
            / max(1, course_count)
        )
        if worst_reqs < threshold and self.stats.interval_requests:
            LOGGER.warning(
                "%.1f%% of requests rejected; accepted %.2f req/s, "
                "slowest course %.2f req/s",
                reject_ratio * 100,
                true_reqs,
                worst_reqs,
            )
        if not self.dashboard.enabled:
            LOGGER.info(
                "sent %.2f req/s, accepted %.2f req/s, %s total",
                reqs,
                true_reqs,
                self.stats.total_requests,
            )
        self._maybe_adjust_rate(true_reqs)

    def _maybe_adjust_rate(self, true_reqs: float) -> None:
        if (
            not self.settings.enabled_dynamic_requests
            or self.stats.interval_requests < 5
        ):
            return
        target = self.settings.requests_per_second
        hard_limit = self.settings.request_speed_hard_limit
        if true_reqs < target * 0.9 and self.limiter.rate < hard_limit:
            self.limiter.set_rate(min(self.limiter.rate * 1.05, hard_limit))
            LOGGER.info(
                "Accepted rate below target; raised pacing to %.2f req/s",
                self.limiter.rate,
            )
        elif true_reqs > target * 1.1:
            self.limiter.set_rate(self.limiter.rate * 0.95)
            LOGGER.info(
                "Accepted rate above target; lowered pacing to %.2f req/s",
                self.limiter.rate,
            )

    def _should_apply_gap(self, *, warmup: bool, started_at: float) -> bool:
        return not (warmup and timer() - started_at < self.settings.warmup_seconds)

    def _wait_seconds(self) -> int:
        current = datetime.now()
        next_min = self.settings.gap - 1 - current.minute % self.settings.gap
        next_sec = 45 - current.second
        return next_min * 60 + next_sec

    def _should_wait(self, wait_seconds: int) -> bool:
        return 0 < wait_seconds < self.settings.gap * 60 - 30

    async def _wait_with_cookie_refresh(
        self,
        wait_seconds: int,
        client: CourseClient,
    ) -> None:
        next_run = datetime.now() + timedelta(seconds=wait_seconds)
        LOGGER.info(
            "Idle for %ss, next round at %s",
            wait_seconds,
            next_run.strftime("%H:%M:%S"),
        )
        self.idle = True
        self.idle_until = next_run
        remaining = wait_seconds
        while remaining > self.settings.cookies_check_interval_seconds + 5:
            await asyncio.sleep(self.settings.cookies_check_interval_seconds)
            remaining -= self.settings.cookies_check_interval_seconds
            await self._refresh_cookies(client)
        if remaining > 0:
            await asyncio.sleep(remaining)
        self.idle = False
        self.idle_until = None

    async def _refresh_cookies(self, client: CourseClient) -> None:
        cookies = await self.login_session.get_cookies(cache=True, domain="jw")
        if not await check_cookies_async(cookies, "jw"):
            LOGGER.warning("Cookies expired; re-authenticating.")
            cookies = await self.login_session.get_cookies(cache=False, domain="jw")
        # The client must be handed the fresh cookies, or re-authenticating is a no-op.
        client.update_cookies(cookies)
