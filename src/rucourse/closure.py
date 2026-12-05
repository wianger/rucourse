from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, time, timedelta

from .client import CourseClient
from .clock import Clock, ServerClock
from .course import Course
from .outcome import Reply

LOGGER = logging.getLogger("rucourse")

NOT_FOUND = "server_error:404"
REOPENS_AT = time(6, 0)
# How often to ask whether the night was shorter than usual. One request: the
# academic system answering anything but "not found" is the whole signal.
PROBE_SECONDS = 15 * 60


def is_not_found(reply: Reply) -> bool:
    return reply.error_code == NOT_FOUND


class Closure:
    """The academic system has gone away for the night.

    Sometimes, around eleven, every request starts coming back "not found",
    and it stays that way until six. Rounds aimed at that win nothing, and
    stopping loses the morning -- so a run in Closure waits, probes now and
    then in case the night was shorter than usual, and resumes Rounds at
    `reopens_at` on the server's clock regardless. The session will be long
    dead by then, so the Closure ends early enough for the Interlude before
    the first Round to check it and sign in again (ADR-0005).
    """

    def __init__(
        self,
        *,
        clock: Clock,
        server_clock: ServerClock,
        ends_early: float = 0,
    ) -> None:
        self.ends_early = ends_early
        """Seconds before `reopens_at` the wait ends, for the session check."""
        self.clock = clock
        self.server_clock = server_clock
        self.resume_at: datetime | None = None
        """Local wall-clock time Rounds resume, while in Closure."""
        self.next_probe: datetime | None = None
        """Local wall-clock time of the next probe, while in Closure."""

    @property
    def closed(self) -> bool:
        return self.resume_at is not None

    def reopens_at(self) -> datetime:
        """The next `reopens_at` on the server's clock, today or tomorrow."""
        now = self.server_clock.now()
        at = datetime.combine(now.date(), REOPENS_AT)
        if at <= now:
            at += timedelta(days=1)
        return at

    async def wait(
        self,
        client: CourseClient,
        course: Course,
        *,
        on_reply: Callable[[Reply], None],
        stop_time: datetime | None = None,
    ) -> None:
        """Sit out the Closure: until a probe is answered, or the system reopens."""
        reopens = self.reopens_at()
        wait_seconds = (reopens - self.server_clock.now()).total_seconds()
        self.resume_at = self.clock.now() + timedelta(seconds=wait_seconds)
        reopens -= timedelta(seconds=self.ends_early)
        LOGGER.warning(
            "教务系统对所有请求都回复「not found」，今晚已关闭。"
            "每 %d 分钟探测一次，%s 恢复。",
            PROBE_SECONDS // 60,
            self.resume_at.strftime("%H:%M"),
        )
        try:
            while True:
                remaining = (reopens - self.server_clock.now()).total_seconds()
                if stop_time is not None:
                    remaining = min(
                        remaining, (stop_time - self.clock.now()).total_seconds()
                    )
                if remaining <= 0:
                    LOGGER.info("关闭结束，教务系统应该已经恢复。")
                    return
                pause = min(remaining, PROBE_SECONDS)
                self.next_probe = self.clock.now() + timedelta(seconds=pause)
                await self.clock.sleep(pause)
                if remaining <= PROBE_SECONDS:
                    continue
                reply = await client.select(course.name, course.payload)
                # A real request, so a real reply: a probe that wins a seat is
                # still a seat.
                on_reply(reply)
                if not is_not_found(reply):
                    LOGGER.info(
                        "提前恢复：教务系统有了回复（%s）。",
                        reply.status,
                    )
                    return
        finally:
            self.resume_at = None
            self.next_probe = None
