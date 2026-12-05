from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime

from .client import CourseClient
from .clock import Clock
from .course import Course
from .outcome import Reply
from .window import RoundWindow

LOGGER = logging.getLogger("rucourse")

NOT_FOUND = "server_error:404"


def is_not_found(reply: Reply) -> bool:
    return reply.error_code == NOT_FOUND


class Closure:
    """The academic system has gone away for the night.

    Sometimes, around eleven, every request starts coming back "not found"
    until the morning. Rounds aimed at that win nothing, and stopping loses
    the morning -- so a run in Closure sends one request at each mark instead
    of a Round, and goes back to Rounds as soon as one is answered. A session
    that died overnight shows in that answer, and is signed in again
    (ADR-0005).
    """

    def __init__(self, *, window: RoundWindow, clock: Clock) -> None:
        self.window = window
        self.clock = clock
        self.closed = False

    async def wait(
        self,
        client: CourseClient,
        course: Course,
        *,
        on_reply: Callable[[Reply], None],
        stop_time: datetime | None = None,
    ) -> None:
        """Probe at each mark until the system answers, or the stop time."""
        LOGGER.warning(
            "教务系统对所有请求都回复「not found」，今晚已关闭。"
            "之后每次放名额时只发一个请求探测，恢复后继续。"
        )
        self.closed = True
        try:
            while True:
                pause = self.window.seconds_to_next_mark()
                if stop_time is not None:
                    left = (stop_time - self.clock.now()).total_seconds()
                    if left <= pause:
                        await self.clock.sleep(max(0.0, left))
                        return
                await self.clock.sleep(pause)
                reply = await client.select(course.name, course.payload)
                # A real request, so a real reply: a probe that wins a seat is
                # still a seat.
                on_reply(reply)
                if not is_not_found(reply):
                    LOGGER.info("教务系统恢复了（%s）。", reply.status)
                    return
        finally:
            self.closed = False
