"""多個 worker 同時釋放逾時訂單，以及與下單同時發生。"""

import asyncio

import pytest

from app.core.checkpoints import Checkpoint, pause_at
from tests.support.accounts import sign_in
from tests.support.api import warm_up
from tests.support.database import wait_until_blocked
from tests.support.events import create_published
from tests.support.orders import (
    let_hold_expire,
    outcome,
    place_order,
    request_order,
    seat_ids,
    sign_in_many,
)
from tests.support.worker import run_task, running_worker

pytestmark = pytest.mark.usefixtures("consistent_data")

TASK = "release_expired_orders"


@pytest.fixture
async def workers(database_url, sql):
    async with running_worker(database_url) as first, running_worker(database_url) as second:
        yield first, second
    # 重複釋放時，座位的張數檢查會撤銷整個 transaction，資料仍然正確，只留下錯誤的日誌
    failures = await sql.fetch(
        "SELECT payload FROM service_logs WHERE event = 'worker_task_failed'"
    )
    assert failures == []


async def released_events(sql) -> int:
    return await sql.fetchval("SELECT count(*) FROM seat_events WHERE status = 'available'")


async def test_second_worker_skips_an_order_being_processed(api, workers, sql):
    """第一個 worker 尚未提交時，第二個跳過該訂單，不等待也不重複釋放。"""
    buyer = await sign_in(api)
    await let_hold_expire(sql, await place_order(buyer, await create_published(api, buyer)))
    with pause_at(Checkpoint.ORDER_EXPIRY_LOCKED) as gate:
        first = asyncio.create_task(run_task(workers[0], TASK))
        await gate.reached()
        async with asyncio.timeout(5):
            await run_task(workers[1], TASK)
        assert await released_events(sql) == 0
        gate.release()
        await first
    assert await released_events(sql) == 1


async def test_worker_with_an_outdated_list_does_not_release_again(api, workers, sql):
    """Q2 第 4 題：兩個 worker 都已列出同一筆訂單，後處理的一方必須發現訂單已結束。

    座位在這段期間已被其他人買走，重複釋放會讓同一個座位再次售出。
    """
    buyer, rival = await sign_in(api), await sign_in(api)
    event = await create_published(api, buyer)
    [seat, *_] = await seat_ids(sql, event)
    await let_hold_expire(sql, await place_order(buyer, event, seats=[seat]))
    with pause_at(Checkpoint.ORDER_EXPIRY_LISTED) as gate:
        outdated = asyncio.create_task(run_task(workers[0], TASK))
        await gate.reached()
        await run_task(workers[1], TASK)
        order = await place_order(rival, event, seats=[seat])
        gate.release()
        await outdated
    row = await sql.fetchrow("SELECT status, order_id FROM seats WHERE id = $1", seat)
    assert tuple(row) == ("held", order["id"])
    assert await released_events(sql) == 1


async def test_many_orders_are_released_once_by_two_workers(api, workers, sql):
    event = await create_published(api, await sign_in(api), seats=40)
    buyers = await sign_in_many(20, api)
    for buyer in buyers:
        await place_order(buyer, event, quantity=2)
    await sql.execute("UPDATE orders SET hold_expires_at = now() - interval '1 second'")
    await asyncio.gather(*(worker.db.ping() for worker in workers for _ in range(5)))
    await asyncio.gather(*(run_task(worker, TASK) for worker in workers))
    assert await sql.fetchval("SELECT count(*) FROM orders WHERE status = 'expired'") == 20
    assert await released_events(sql) == 40


async def test_order_waits_for_the_worker_and_uses_the_released_quota(api, workers, sql):
    """worker 正在釋放時，同一人的下單等待其完成，不可誤判為已達上限，也不可重複釋放。"""
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    await let_hold_expire(sql, await place_order(buyer, event, quantity=4))
    with pause_at(Checkpoint.ORDER_EXPIRY_LOCKED) as gate:
        releasing = asyncio.create_task(run_task(workers[0], TASK))
        await gate.reached()
        order = asyncio.create_task(request_order(buyer, event, quantity=4))
        await wait_until_blocked(sql)
        gate.release()
        await releasing
        assert outcome(await order) == "201"
    assert await released_events(sql) == 4


async def test_orders_and_workers_compete_for_released_seats(api, workers, sql):
    """座位陸續回流時持續下單，任何時刻都不會重複售出。"""
    event = await create_published(api, await sign_in(api), seats=10)
    buyers = await sign_in_many(12, api)
    await warm_up(api)
    stop = asyncio.Event()

    async def keep_releasing(worker) -> None:
        while not stop.is_set():
            # 隨機讓一部分訂單到期，模擬使用者放棄付款
            await sql_lock_free_expire(worker)
            await run_task(worker, TASK)

    async def sql_lock_free_expire(worker) -> None:
        async with worker.db.transaction() as connection:
            await connection.exec_driver_sql("""
                UPDATE orders SET hold_expires_at = clock_timestamp()
                WHERE id IN (
                    SELECT id FROM orders WHERE status = 'pending_payment'
                    ORDER BY id LIMIT 2 FOR UPDATE SKIP LOCKED
                )
            """)

    async def keep_buying(buyer) -> list[str]:
        return [outcome(await request_order(buyer, event, quantity=2)) for _ in range(8)]

    releasing = [asyncio.create_task(keep_releasing(worker)) for worker in workers]
    results = await asyncio.gather(*(keep_buying(buyer) for buyer in buyers))
    stop.set()
    await asyncio.gather(*releasing)
    outcomes = {result for each in results for result in each}
    assert outcomes <= {"201", "seats_unavailable", "purchase_limit_exceeded"}
    # 座位確實回流並再次售出，否則這個測試沒有測到競爭
    assert await sql.fetchval("SELECT count(*) FROM order_items") > 10
