"""多個 worker 同時編號、與下單同時發生，以及編號途中被 kill -9。"""

import asyncio

import asyncpg
import pytest

from app.core.checkpoints import Checkpoint, pause_at
from tests.support.accounts import sign_in
from tests.support.api import warm_up
from tests.support.events import create_published
from tests.support.orders import cancel_order, place_order, request_order, sign_in_many
from tests.support.processes import KILLED, worker_process
from tests.support.waiting import wait_until_equal
from tests.support.worker import run_task, running_worker

pytestmark = pytest.mark.usefixtures("consistent_data")

TASK = "number_seat_events"


@pytest.fixture
async def workers(database_url, sql):
    async with running_worker(database_url) as first, running_worker(database_url) as second:
        yield first, second
    failures = await sql.fetch(
        "SELECT payload FROM service_logs WHERE event = 'worker_task_failed'"
    )
    assert failures == []


INSERT_EVENT = """
    INSERT INTO seat_events (event_id, seat_id, status, seat_version)
    VALUES (1, $1, 'held', 2) RETURNING id
"""


async def numbers(sql) -> dict[int, int | None]:
    rows = await sql.fetch("SELECT id, seq FROM seat_events ORDER BY id")
    return {row["id"]: row["seq"] for row in rows}


@pytest.fixture
async def without_seats(sql):
    """直接寫入事件的測試沒有對應的座位，結束前清除，否則一致性檢查會失敗。"""
    yield
    await sql.execute("TRUNCATE seat_events")


async def test_published_numbers_never_change(workers, sql, database_url, without_seats):
    """較早取得 id 的 transaction 可能較晚提交。另一個 worker 若在此時編號，會改變已推送的序號，
    客戶端因此漏掉較晚提交的事件，而且無法察覺。
    """
    slow = await asyncpg.connect(database_url)
    try:
        transaction = slow.transaction()
        await transaction.start()
        earlier = await slow.fetchval(INSERT_EVENT, 1)
        later = await sql.fetchval(INSERT_EVENT, 2)
        assert earlier < later
        with pause_at(Checkpoint.SEAT_EVENTS_NUMBERED) as gate:
            first = asyncio.create_task(run_task(workers[0], TASK))
            await gate.reached()
            await transaction.commit()
            # 第一個 worker 尚未提交，因此第二個略過這個活動，不等待
            async with asyncio.timeout(5):
                await run_task(workers[1], TASK)
            assert await numbers(sql) == {earlier: None, later: None}
            gate.release()
            await first
    finally:
        await slow.close()
    assert await numbers(sql) == {earlier: None, later: 1}
    await run_task(workers[1], TASK)
    assert await numbers(sql) == {earlier: 2, later: 1}


async def test_events_are_numbered_while_orders_are_placed(api, workers, sql):
    """下單、取消與兩個 worker 同時進行。順序與連續性由一致性檢查確認。"""
    event = await create_published(api, await sign_in(api), seats=20)
    buyers = await sign_in_many(10, api)
    await warm_up(api)
    stop = asyncio.Event()
    batches = 0

    async def keep_numbering(worker) -> None:
        nonlocal batches
        while not stop.is_set():
            before = await highest()
            await run_task(worker, TASK)
            batches += await highest() > before

    async def highest() -> int:
        async with api.runtime.db.autocommit() as connection:
            result = await connection.exec_driver_sql(
                "SELECT coalesce(max(seq), 0) FROM seat_events"
            )
            return result.scalar_one()

    async def keep_buying(buyer) -> None:
        for _ in range(8):
            response = await request_order(buyer, event, quantity=2)
            if response.status_code == 201:
                await cancel_order(buyer, response.json())

    numbering = [asyncio.create_task(keep_numbering(worker)) for worker in workers]
    await asyncio.gather(*map(keep_buying, buyers))
    stop.set()
    await asyncio.gather(*numbering)
    # 確實分成許多批，否則沒有測到同時發生的情況
    assert batches > 5
    await run_task(workers[0], TASK)
    assert await sql.fetchval("SELECT count(*) FROM seat_events WHERE seq IS NULL") == 0
    assert await highest() > 100


async def test_killed_while_numbering(api, sql, database_url):
    """Q2：編號尚未提交時被 kill -9，由另一個 worker 接續，不遺漏也不重複。"""
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    await place_order(buyer, event, quantity=3)
    with worker_process(
        "short", database_url, CHECKPOINT_KILL_AT=Checkpoint.SEAT_EVENTS_NUMBERED
    ) as worker:
        assert worker.wait_for_exit() == KILLED
    assert set((await numbers(sql)).values()) == {None}
    await place_order(buyer, event, quantity=1)

    async def assigned() -> list[int]:
        return sorted(seq for seq in (await numbers(sql)).values() if seq is not None)

    with worker_process("short", database_url):
        await wait_until_equal(assigned, [1, 2, 3, 4])
