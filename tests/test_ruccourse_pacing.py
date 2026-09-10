from timeit import default_timer as timer

from ruccourse.pacing import RateLimiter


async def test_rate_limiter_paces_requests() -> None:
    limiter = RateLimiter(50)
    start = timer()
    for _ in range(5):
        await limiter.wait()
    # The first wait returns immediately; the other four cost 1/50s each.
    assert timer() - start >= 4 / 50 * 0.8
