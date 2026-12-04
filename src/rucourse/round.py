from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Callable

from .client import CourseClient
from .course import Course
from .outcome import Reply
from .pacing import RateLimiter
from .window import Phase

LOGGER = logging.getLogger("rucourse")


class Round:
    """One volley of requests, aimed at a single opening of the window.

    Sends until the window closes, the course list empties, or the run ends --
    then waits for what it launched. Requests go out as background tasks:
    awaiting each reply would cap the rate at one per round trip.
    """

    def __init__(
        self,
        *,
        client: CourseClient,
        limiter: RateLimiter,
        phase: Callable[[], Phase],
        on_reply: Callable[[Reply, Course, list[Course]], None],
    ) -> None:
        self.client = client
        self.limiter = limiter
        self.phase = phase
        self.on_reply = on_reply
        self.sent = 0
        """Requests launched during the last round."""
        self._launched: Counter[int] = Counter()
        """Per course, over the whole run."""

    async def run(self, courses: list[Course]) -> None:
        self.sent = 0
        requests: list[asyncio.Task[None]] = []
        try:
            while courses and self.phase() is Phase.SENDING:
                await self.limiter.wait()
                if not courses or self.phase() is not Phase.SENDING:
                    break  # the wait for the pacer outlasted the window
                # Whichever was asked for least: a rotating index would skip a
                # course whenever another one is removed mid-round.
                course = min(courses, key=lambda c: self._launched[c.position])
                self._launched[course.position] += 1
                self.sent += 1
                requests.append(asyncio.create_task(self._send(course, courses)))
        finally:
            # An interrupted run still hears the answers to what it asked.
            await asyncio.gather(*requests)

    async def _send(self, course: Course, courses: list[Course]) -> None:
        try:
            reply = await self.client.select(course.name, course.payload)
            self.on_reply(reply, course, courses)
        except Exception:
            LOGGER.exception("Unexpected error while requesting %s", course.name)
