from __future__ import annotations

import logging

from .clock import Clock, SystemClock
from .settings import CourseSettings

LOGGER = logging.getLogger("ruccourse")


class RateLimiter:
    """Paces request *launches*, not completions.

    Launching is what this can control; how quickly the academic system
    answers is its own business. Spacing launches evenly rather than firing
    them in clumps is also what keeps a round from looking like an attack.
    """

    def __init__(self, rate: float, clock: Clock | None = None) -> None:
        self.rate = max(rate, 0.001)
        self.clock: Clock = clock or SystemClock()
        self._next_at = self.clock.monotonic()

    def set_rate(self, rate: float) -> None:
        self.rate = max(rate, 0.001)

    async def wait(self) -> None:
        now = self.clock.monotonic()
        if self._next_at > now:
            await self.clock.sleep(self._next_at - now)
        self._next_at = max(self._next_at, self.clock.monotonic()) + 1 / self.rate


class RateController:
    """Nudges the launch rate toward the *accepted* rate, when enabled.

    Launching faster than the academic system will accept wins nothing and
    only adds to the queue that is already the problem, so the target is the
    accepted rate, not the sent one. Off by default: the hard limit is the
    guarantee, and this only moves within it.
    """

    def __init__(self, limiter: RateLimiter, settings: CourseSettings) -> None:
        self.limiter = limiter
        self.settings = settings

    def adjust(self, true_reqs: float, round_requests: int) -> None:
        # Under five requests the rate is noise, and acting on noise oscillates.
        if not self.settings.enabled_dynamic_requests or round_requests < 5:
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
