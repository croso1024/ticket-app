import asyncio

import pytest

from app.core.checkpoints import Checkpoint, checkpoint, pause_at

POINT = Checkpoint.WORKER_STARTED


async def test_does_nothing_by_default():
    async with asyncio.timeout(1):
        await checkpoint(POINT)


async def test_task_stops_until_released():
    steps = []

    async def operation():
        steps.append("before")
        await checkpoint(POINT)
        steps.append("after")

    with pause_at(POINT) as gate:
        task = asyncio.create_task(operation())
        await gate.reached()
        await asyncio.sleep(0)
        assert steps == ["before"]
        gate.release()
        await task
    assert steps == ["before", "after"]


async def test_only_the_first_arrivals_are_stopped():
    with pause_at(POINT, limit=1) as gate:
        first = asyncio.create_task(checkpoint(POINT))
        await gate.reached()
        async with asyncio.timeout(1):
            await checkpoint(POINT)
        assert not first.done()
        gate.release()
        await first


async def test_can_wait_for_several_arrivals():
    with pause_at(POINT, limit=2) as gate:
        first = asyncio.create_task(checkpoint(POINT))
        await gate.reached()
        with pytest.raises(TimeoutError):
            await gate.reached(2, timeout=0.01)
        second = asyncio.create_task(checkpoint(POINT))
        await gate.reached(2)
        gate.release()
        await asyncio.gather(first, second)


async def test_leaving_the_block_releases_stopped_tasks():
    with pause_at(POINT) as gate:
        task = asyncio.create_task(checkpoint(POINT))
        await gate.reached()
    async with asyncio.timeout(1):
        await task


async def test_reached_fails_when_nothing_arrives():
    with pause_at(POINT) as gate, pytest.raises(TimeoutError):
        await gate.reached(timeout=0.01)


async def test_same_checkpoint_cannot_be_paused_twice():
    with pause_at(POINT), pytest.raises(RuntimeError), pause_at(POINT):
        pass
