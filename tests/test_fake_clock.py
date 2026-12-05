from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest
from fake_clock import FakeClock  # type: ignore[import-untyped]


async def test_sleeping_costs_no_real_time() -> None:
    """The point of the whole thing: a night of waiting runs in milliseconds."""
    clock = FakeClock()
    started = asyncio.get_running_loop().time()

    await clock.run(clock.sleep(8 * 60 * 60))

    assert clock.elapsed == pytest.approx(8 * 60 * 60)
    assert asyncio.get_running_loop().time() - started < 1.0


async def test_concurrent_sleepers_wake_in_order() -> None:
    """Time may only move to the *earliest* deadline anyone is waiting on.

    Jumping to whichever sleeper happened to ask first would let a task with a
    long wait skip past one with a short one -- which, in a run, is a request
    going out after the window it belonged to has closed.
    """
    clock = FakeClock()
    woke: list[str] = []

    async def waiter(name: str, seconds: float) -> None:
        await clock.sleep(seconds)
        woke.append(name)

    async def all_of_them() -> None:
        async with asyncio.TaskGroup() as group:
            group.create_task(waiter("late", 300))
            group.create_task(waiter("early", 5))
            group.create_task(waiter("middle", 60))

    await clock.run(all_of_them())

    assert woke == ["early", "middle", "late"]
    assert clock.elapsed == pytest.approx(300)


async def test_a_cancelled_sleeper_does_not_pin_the_clock() -> None:
    """A cancelled wait still sits at the front of the queue of deadlines."""
    clock = FakeClock()

    async def body() -> None:
        cancelled = asyncio.create_task(clock.sleep(1))
        await asyncio.sleep(0)
        cancelled.cancel()
        await clock.sleep(120)

    await clock.run(body())

    assert clock.elapsed == pytest.approx(120)


def test_the_wall_clock_follows_the_elapsed_time() -> None:
    start = datetime(2026, 9, 10, 23, 55, 0)
    clock = FakeClock(start)

    clock.advance(10 * 60)

    assert clock.now() == start + timedelta(minutes=10)
    assert clock.monotonic() == pytest.approx(600)


async def test_advancing_by_hand_wakes_whatever_it_reaches() -> None:
    clock = FakeClock()
    woken = False

    async def waiter() -> None:
        nonlocal woken
        await clock.sleep(30)
        woken = True

    task = asyncio.create_task(waiter())
    await asyncio.sleep(0)
    clock.advance(45)
    await task

    assert woken is True


async def test_a_zero_wait_still_yields() -> None:
    """A zero-length wait that kept control would starve every other task."""
    clock = FakeClock()
    order: list[str] = []

    async def spinner() -> None:
        for _ in range(3):
            order.append("spin")
            await clock.sleep(0)

    async def other() -> None:
        order.append("other")

    async with asyncio.TaskGroup() as group:
        group.create_task(spinner())
        group.create_task(other())

    assert "other" in order[:3]
