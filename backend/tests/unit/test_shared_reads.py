"""同時的請求共用一次讀取，但不可得到請求到達之前就開始讀取的內容。"""

import asyncio

import pytest

from app.modules.realtime.seat_maps import natural_key
from app.modules.realtime.shared_reads import SharedReads


class Source:
    """每次讀取都停住，直到放行。回傳開始讀取當下的值。"""

    def __init__(self) -> None:
        self.value = 0
        self.started: list[str] = []
        self.release = asyncio.Event()

    async def read(self, key: str) -> int:
        self.started.append(key)
        value = self.value
        await self.release.wait()
        return value


@pytest.fixture
def source() -> Source:
    return Source()


async def settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_simultaneous_requests_share_one_read(source):
    reads = SharedReads(source.read)
    requests = [asyncio.create_task(reads.get("a")) for _ in range(100)]
    await settle()
    source.release.set()
    assert await asyncio.gather(*requests) == [0] * 100
    assert source.started == ["a"]


async def test_request_does_not_join_a_read_that_already_started(source):
    reads = SharedReads(source.read)
    first = asyncio.create_task(reads.get("a"))
    await settle()
    source.value = 1
    # 等待第一次讀取完成後才開始，三個請求共用
    later = [asyncio.create_task(reads.get("a")) for _ in range(3)]
    await settle()
    assert source.started == ["a"]
    source.release.set()
    assert await first == 0
    assert await asyncio.gather(*later) == [1, 1, 1]
    assert source.started == ["a", "a"]


async def test_different_keys_do_not_wait_for_each_other(source):
    reads = SharedReads(source.read)
    requests = [asyncio.create_task(reads.get(key)) for key in ("a", "b")]
    await settle()
    assert source.started == ["a", "b"]
    source.release.set()
    await asyncio.gather(*requests)


async def test_failure_reaches_every_request_and_the_next_read_starts_again():
    attempts = 0

    async def read(_: str) -> int:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("失敗")
        return attempts

    reads = SharedReads(read)
    results = await asyncio.gather(*(reads.get("a") for _ in range(3)), return_exceptions=True)
    assert [type(result) for result in results] == [RuntimeError] * 3
    assert await reads.get("a") == 2


async def test_cancelled_request_does_not_affect_the_others(source):
    reads = SharedReads(source.read)
    first, second = (asyncio.create_task(reads.get("a")) for _ in range(2))
    await settle()
    first.cancel()
    await settle()
    source.release.set()
    assert await second == 0
    assert first.cancelled()


@pytest.mark.parametrize(
    "ordered",
    [
        ["1", "2", "10", "11"],
        ["A1", "A2", "A10", "B1"],
        ["", "1", "1樓", "2樓", "VIP"],
        ["01", "1", "02"],
        ["2-1", "2-10", "10-1"],
    ],
)
def test_rows_are_sorted_naturally(ordered):
    assert sorted(reversed(ordered), key=natural_key) == ordered
