from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Iterable
from contextlib import suppress
from datetime import datetime
from timeit import default_timer as timer
from typing import Any

from rich.console import Console
from ruclogin import LoginSession, check_cookies_detailed

from .client import CourseClient
from .clock import ServerClock
from .courses import (
    load_courses,
    load_headers,
    semester_label,
    validate_courses,
)
from .models import course_name
from .outcome import (
    REJECT_ERROR_CODES,
    SERVER_ERROR_PREFIX,
    Outcome,
    SelectionResult,
)
from .paths import CoursePaths
from .player import Player
from .settings import CourseSettings, load_settings
from .stats import RunStats
from .ui import RunDashboard, format_duration
from .window import RoundWindow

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
        # Purely a dedupe for the "unknown errorCode" warning: the Outcome
        # itself is decided by classify_result, not by this set.
        self.warned_error_codes = set(REJECT_ERROR_CODES)
        self.stats = RunStats()
        self.selected: list[str] = []
        self.pending: list[dict[str, Any]] = []
        # Rounds are aimed at a second on the server's clock, not on ours.
        self.clock = ServerClock()
        self.window = RoundWindow(self.settings, self.clock)
        self._launched: Counter[str] = Counter()
        self._warned_this_round = False
        # Position in courses.json is the preference order; see _next_course.
        self._priority: dict[str, int] = {}
        # Always a real object; a disabled one renders nothing.
        self.dashboard = dashboard or RunDashboard(Console(), enabled=False)
        self.idle = False
        self.deadline: datetime | None = None
        self.limiter = RateLimiter(self.settings.requests_per_second)
        # One Console for everything on screen: a second one would draw its own
        # live region on top of the dashboard.
        self.login_session = LoginSession(
            paths=self.paths.login_paths,
            console=self.dashboard.console,
        )
        self.player = Player(self.paths.package_ring_file, silent=self.settings.silent)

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
        # Including the settings: a preflight that passes and a run that then
        # refuses to start is the worst possible time to find out.
        self.validate_settings()
        courses = load_courses(self.paths)
        if not courses:
            msg = f"Course list is empty: {self.paths.courses_file}"
            raise ValueError(msg)
        headers = load_headers(self.paths)
        if not headers:
            msg = f"Headers file is empty or malformed: {self.paths.headers_file}"
            raise ValueError(msg)
        validate_courses(courses)
        cookies = await self.login_session.get_cookies(
            cache=True, domain="jw", interactive=False
        )
        if not cookies:
            msg = (
                "Not authenticated against the academic system; "
                "run `ruclogin login` first."
            )
            raise RuntimeError(msg)
        check = await check_cookies_detailed(
            cookies,
            "jw",
            timeout=self.settings.cookies_check_timeout_seconds,
        )
        if not check.reachable:
            # Sending the user off to sign in again would be the wrong advice:
            # the saved session was never given a chance to prove itself.
            msg = (
                "Could not reach the academic system to verify the session; "
                "check the network (or the VPN) and try again."
            )
            raise RuntimeError(msg)
        if check.message is None:
            msg = (
                "The saved session was rejected by the academic system; "
                "run `ruclogin login` again."
            )
            raise RuntimeError(msg)
        return check.message

    async def run(self, *, burst: bool = False) -> None:
        self.validate_settings()
        courses = load_courses(self.paths)
        headers = load_headers(self.paths)
        if not courses:
            msg = "Course list is empty; run `ruccourse collect` first."
            raise ValueError(msg)
        self.pending = courses
        self._priority = {
            course_name(payload): position for position, payload in enumerate(courses)
        }
        semester = semester_label(courses[0])
        LOGGER.info(
            "Starting: %s, %s course(s) at %.1f req/s (max %s in flight)",
            semester,
            len(courses),
            self.settings.requests_per_second,
            self.settings.max_concurrent_requests,
        )
        for position, payload in enumerate(courses, start=1):
            LOGGER.info("Target course %s: %s", position, course_name(payload))
        LOGGER.info("Rounds: %s", self.window.schedule())
        if not burst:
            LOGGER.info(
                "First round opens at %s",
                self.window.next_open().strftime("%H:%M:%S"),
            )
        if self.deadline is not None:
            LOGGER.info("Stopping at %s", self.deadline.strftime("%Y-%m-%d %H:%M:%S"))
        LOGGER.info("Config: %s", self.paths.config_file)
        LOGGER.info("Log:    %s", self.paths.log_file)
        cookies = await self.login_session.get_cookies(cache=True, domain="jw")
        stop_signal = asyncio.Event()
        start = timer()
        self.stats.reset_interval([course_name(payload) for payload in courses])
        self._warned_this_round = False
        try:
            with self.dashboard:
                async with (
                    CourseClient(
                        cookies=cookies,
                        headers=headers,
                        settings=self.settings,
                        clock=self.clock,
                    ) as client,
                    asyncio.TaskGroup() as task_group,
                ):
                    task_group.create_task(
                        self._log_loop(stop_signal, courses, started_at=start)
                    )
                    await self._request_loop(
                        client,
                        courses,
                        burst=burst,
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
        burst: bool,
        started_at: float,
        stop_signal: asyncio.Event,
    ) -> None:
        # Requests go out as background tasks. Awaiting client.select() inline
        # would cap throughput at one round trip (a 300ms RTT means ~3 req/s), so
        # the configured rate could never be reached. The limiter paces launches;
        # the semaphore bounds how many requests are in flight.
        inflight: set[asyncio.Task[None]] = set()
        slots = asyncio.Semaphore(self.settings.max_concurrent_requests)
        try:
            while courses:
                if self._past_deadline():
                    LOGGER.info("Reached the configured stop time.")
                    break
                if self._window_applies(burst=burst, started_at=started_at):
                    await self._idle_until_next_round(client, courses, inflight)
                    if not courses or self._past_deadline():
                        break
                await self.limiter.wait()
                await slots.acquire()
                if not courses:
                    slots.release()
                    break
                if (
                    self._window_applies(burst=burst, started_at=started_at)
                    and not self.window.is_open()
                ):
                    # Waiting for the pacer or for a free slot can carry us past
                    # the close of the window; the check at the top of the loop
                    # happened before both.
                    slots.release()
                    continue
                payload = self._next_course(courses)
                task = asyncio.create_task(
                    self._dispatch(client, payload, courses, slots)
                )
                inflight.add(task)
                task.add_done_callback(inflight.discard)
        finally:
            await self._drain(inflight)
        if not courses:
            LOGGER.info("All courses resolved")
        stop_signal.set()

    def _past_deadline(self) -> bool:
        return self.deadline is not None and datetime.now() >= self.deadline

    def _capped_wait(self, wait_seconds: float) -> float:
        """Never idle past the stop time -- `--until 08:00` means 08:00."""
        if self.deadline is None:
            return wait_seconds
        left = (self.deadline - datetime.now()).total_seconds()
        return min(wait_seconds, max(left, 0.0))

    def _next_course(self, courses: list[dict[str, Any]]) -> dict[str, Any]:
        """Pick the course to aim the next request at.

        Whichever has had the fewest requests launched at it, weighted by its
        position in the list. A rotating index skips a course whenever another
        one is removed mid-round; counting launches cannot. Weighting matters
        because the category quota is shared: winning a lower-choice course can
        spend the quota that the top choice needed.
        """
        weight = self.settings.priority_weight

        def cost(item: dict[str, Any]) -> float:
            position = self._priority.get(course_name(item), 0)
            # Dividing, not multiplying: the cost of a lower choice has to grow
            # *faster* for it to be picked less often. Multiplying gave the
            # bottom of the list the larger share -- exactly backwards, and
            # invisible at the default weight of 1.
            return self._launched[course_name(item)] / weight**position

        payload = min(courses, key=cost)
        self._launched[course_name(payload)] += 1
        return payload

    async def _idle_until_next_round(
        self,
        client: CourseClient,
        courses: list[dict[str, Any]],
        inflight: set[asyncio.Task[None]],
    ) -> None:
        """Sit out the wait before the next round, if there is one to sit out."""
        if self.window.is_open():
            return
        await self._drain(inflight)
        # Recompute after draining rather than reusing the figure from before
        # it: an in-flight request can take as long as the request timeout to
        # finish, and waiting out a stale figure on top of that sleeps straight
        # through the start of the round.
        wait_seconds = self._capped_wait(self.window.wait_seconds())
        if wait_seconds > 0:
            self.idle = True
            try:
                await self.window.idle(
                    wait_seconds,
                    refresh=lambda: self._refresh_cookies(client),
                    warm_up=lambda: self._warm_up(client),
                )
            finally:
                self.idle = False
        self.stats.reset_interval([course_name(payload) for payload in courses])
        self._warned_this_round = False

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

    def _warn_about_new_error_code(self, result: SelectionResult) -> None:
        """Say something the first time an outcome we do not recognise shows up."""
        if not result.unproductive or result.error_code in self.warned_error_codes:
            return
        # An undelivered request carries our own synthesised code and already
        # reads as "network: ..." in the table; warning about it as an
        # unrecognised server reply points the finger in the wrong direction.
        if result.outcome is Outcome.UNDELIVERED:
            return
        self.warned_error_codes.add(result.error_code)
        if result.error_code.startswith(SERVER_ERROR_PREFIX):
            LOGGER.warning(
                "The academic system refused the request with %s.", result.status
            )
            return
        LOGGER.warning(
            "Unknown errorCode %r; counting it as unproductive. "
            "Full response: %s",
            result.error_code,
            result.response,
        )

    def _handle_result(
        self,
        result: SelectionResult,
        payload: dict[str, Any],
        courses: list[dict[str, Any]],
    ) -> None:
        self.stats.record(result)
        self._warn_about_new_error_code(result)
        if not result.resolved:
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
                idle_until=self.window.idle_until,
                clock_offset=self.clock.offset,
            )
            since_report += tick
            if since_report < self.settings.log_interval_seconds or self.idle:
                # Between rounds nothing is sent, and a "0.00 req/s" line every
                # interval would bury the run in hundreds of useless entries.
                continue
            since_report = 0.0
            self._report(len(course_list))

    def _report(self, course_count: int) -> None:
        reqs, true_reqs, unproductive_ratio, worst_reqs = self.stats.rates()
        threshold = (
            self.settings.reject_warning_threshold
            * self.settings.requests_per_second
            / max(1, course_count)
        )
        # Only when requests are actually being turned away. In the first
        # seconds of a round the replies have not landed yet, so the accepted
        # rate always reads low -- warning on that alone cried wolf every round.
        # Once per round, too: the same line every two seconds is fifteen
        # copies of one fact.
        if worst_reqs < threshold and self.stats.interval_unproductive:
            self._warn_about_losses(unproductive_ratio, true_reqs, worst_reqs)
        if not self.dashboard.enabled:
            LOGGER.info(
                "sent %.2f req/s, accepted %.2f req/s, %s total",
                reqs,
                true_reqs,
                self.stats.total_requests,
            )
        self._maybe_adjust_rate(true_reqs)

    def _warn_about_losses(
        self,
        unproductive_ratio: float,
        true_reqs: float,
        worst_reqs: float,
    ) -> None:
        if self._warned_this_round:
            return
        self._warned_this_round = True
        undelivered = self.stats.interval_undelivered
        if undelivered * 2 >= self.stats.interval_unproductive:
            # Most of the losses never reached the academic system, so this is
            # a network problem here. Saying "rejected" would send the user
            # tuning requests_per_second, which is not what is wrong.
            LOGGER.warning(
                "%s of %s requests never reached the server; the connection is "
                "the limit, not the server. Accepted %.2f req/s.",
                undelivered,
                self.stats.interval_requests,
                true_reqs,
            )
            return
        LOGGER.warning(
            "%.1f%% of requests rejected; accepted %.2f req/s, "
            "slowest course %.2f req/s",
            unproductive_ratio * 100,
            true_reqs,
            worst_reqs,
        )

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

    def _window_applies(self, *, burst: bool, started_at: float) -> bool:
        return not (burst and timer() - started_at < self.settings.burst_seconds)

    async def _warm_up(self, client: CourseClient) -> None:
        started = timer()
        opened = await client.warm_up()
        LOGGER.debug("Warmed %s connection(s) in %.2fs", opened, timer() - started)

    async def _refresh_cookies(self, client: CourseClient) -> None:
        cookies = await self.login_session.get_cookies(cache=True, domain="jw")
        check = await check_cookies_detailed(
            cookies,
            "jw",
            timeout=self.settings.cookies_check_timeout_seconds,
        )
        if not check.valid and not check.reachable:
            # A timed-out check is not an expired session. Re-authenticating on
            # one would open a browser mid-run and stall the round; the next
            # check is only seconds away, so keep the cookies and carry on.
            LOGGER.warning("Session check did not complete; keeping the session.")
        elif not check.valid:
            LOGGER.warning("Cookies expired; re-authenticating.")
            try:
                # The sign-in prompt and the live table fight over the terminal,
                # and the instructions are what the user needs to read right then.
                with self.dashboard.paused():
                    cookies = await self.login_session.get_cookies(
                        cache=False, domain="jw"
                    )
            except (TimeoutError, RuntimeError, OSError) as exc:
                # Nobody was at the keyboard to finish the sign-in, or the
                # browser would not start. Losing the whole run over that is
                # worse than carrying on: the next check is seconds away, and
                # an unattended run is exactly when this happens.
                LOGGER.warning("Re-authentication failed (%s); still trying.", exc)
                return
        # The client must be handed the fresh cookies, or re-authenticating is a no-op.
        client.update_cookies(cookies)
