from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import replace

from .client import CourseClient
from .clock import Clock, SystemClock
from .course import Course
from .outcome import SelectionResult
from .pacing import RateLimiter
from .settings import CourseSettings

LOGGER = logging.getLogger("ruccourse")


async def drain(inflight: set[asyncio.Task[None]]) -> None:
    """Wait for every launched request to finish, however it finishes."""
    if inflight:
        await asyncio.gather(*list(inflight), return_exceptions=True)


class CourseSelector:
    """Chooses which course the next request is aimed at.

    Whichever has had the fewest requests launched at it, weighted by its
    preference position. A rotating index skips a course whenever another one
    is removed mid-round; counting launches cannot. Weighting matters because
    the category quota is shared: winning a lower-choice course can spend the
    quota that the top choice needed.

    Launch counts are cumulative across the whole run, not per round, so a
    course that was resolved late does not distort the share afterwards.
    """

    def __init__(self, weight: float) -> None:
        self.weight = weight
        self._launched: Counter[int] = Counter()

    def next_course(self, courses: list[Course]) -> Course:
        def cost(course: Course) -> float:
            # Dividing, not multiplying: the cost of a lower choice has to grow
            # *faster* for it to be picked less often. Multiplying gave the
            # bottom of the list the larger share -- exactly backwards, and
            # invisible at the default weight of 1.
            return self._launched[course.position] / self.weight**course.position

        course = min(courses, key=cost)
        self._launched[course.position] += 1
        return course

    def launched(self, course: Course) -> int:
        return self._launched[course.position]


class Round:
    """One burst of requests, aimed at a single opening of the window.

    Sends until the window closes under it, the course list empties, or the
    run's stop time arrives -- then waits for what it launched and returns.
    The caller owns everything between rounds; this owns everything within one.

    Requests go out as background tasks. Awaiting `client.select()` inline
    would cap throughput at one round trip (a 300ms RTT means ~3 req/s), so the
    configured rate could never be reached. The limiter paces launches; the
    semaphore bounds how many are in flight at once.
    """

    def __init__(
        self,
        *,
        client: CourseClient,
        settings: CourseSettings,
        limiter: RateLimiter,
        selector: CourseSelector,
        is_open: Callable[[], bool],
        is_finished: Callable[[], bool],
        on_result: Callable[[SelectionResult, Course, list[Course]], None],
        clock: Clock | None = None,
    ) -> None:
        self.client = client
        self.settings = settings
        self.limiter = limiter
        self.selector = selector
        self.is_open = is_open
        self.is_finished = is_finished
        self.on_result = on_result
        self.clock: Clock = clock or SystemClock()
        self.sent = 0
        """Requests launched over the whole run."""
        self.sent_this_round = 0
        self.peak_inflight = 0
        """The most requests in flight at once during the last round."""

    async def run(self, courses: list[Course]) -> None:
        inflight: set[asyncio.Task[None]] = set()
        slots = asyncio.Semaphore(self.settings.max_concurrent_requests)
        self.sent_this_round = 0
        self.peak_inflight = 0
        try:
            while courses and self.is_open() and not self.is_finished():
                await self.limiter.wait()
                await slots.acquire()
                if not courses:
                    slots.release()
                    break
                if not self.is_open():
                    # Waiting for the pacer or for a free slot can carry us past
                    # the close of the window; the check at the top of the loop
                    # happened before both.
                    slots.release()
                    break
                course = self.selector.next_course(courses)
                task = asyncio.create_task(self._send(course, courses, slots))
                inflight.add(task)
                task.add_done_callback(inflight.discard)
                self.sent += 1
                self.sent_this_round += 1
                self.peak_inflight = max(self.peak_inflight, len(inflight))
        finally:
            await drain(inflight)

    async def _send(
        self,
        course: Course,
        courses: list[Course],
        slots: asyncio.Semaphore,
    ) -> None:
        try:
            # Stamped here, not in the client, so a stand-in client's replies
            # are timed exactly as real ones are.
            sent_at = self.clock.now()
            started = self.clock.monotonic()
            result = await self.client.select(course.name, course.payload)
            result = replace(
                result,
                sent_at=sent_at,
                latency=self.clock.monotonic() - started,
            )
            self.on_result(result, course, courses)
        except Exception:
            LOGGER.exception("Unexpected error while requesting %s", course.name)
        finally:
            slots.release()
