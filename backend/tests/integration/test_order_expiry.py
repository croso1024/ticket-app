"""背景工作釋放逾時的訂單（B1、B10、B23）。"""

import json
from datetime import timedelta

import pytest
import time_machine
from sqlalchemy import text

from app.modules.orders.expiry import LIST_OVERDUE
from tests.support.accounts import sign_in
from tests.support.events import create_published
from tests.support.orders import let_hold_expire, place_order, request_order, seat_ids
from tests.support.worker import run_task, running_worker

pytestmark = pytest.mark.usefixtures("consistent_data")

TASK = "release_expired_orders"


@pytest.fixture
async def worker(database_url):
    async with running_worker(database_url) as runtime:
        yield runtime


@pytest.mark.parametrize("hours", [-1, 0, 1])
async def test_only_overdue_orders_are_released(api, worker, sql, hours):
    """應用程式的時鐘偏移一小時，結果必須不變：未到期的不可提早釋放，已到期的不可延後。"""
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    seats = await seat_ids(sql, event)
    overdue = await place_order(buyer, event, seats=seats[:2])
    current = await place_order(buyer, event, seats=seats[2:3])
    now = await sql.fetchval("SELECT now()")
    with time_machine.travel(now + timedelta(hours=hours), tick=True):
        await run_task(worker, TASK)
        assert await sql.fetchval("SELECT count(*) FROM orders WHERE status = 'expired'") == 0
        await let_hold_expire(sql, overdue)
        await run_task(worker, TASK)
    rows = await sql.fetch("SELECT id, status FROM orders ORDER BY id")
    assert [tuple(row) for row in rows] == [
        (overdue["id"], "expired"),
        (current["id"], "pending_payment"),
    ]
    rows = await sql.fetch("SELECT status, order_id FROM seats ORDER BY id")
    available = ("available", None)
    assert [tuple(row) for row in rows] == [
        available,
        available,
        ("held", current["id"]),
        available,
    ]
    # 座位與額度都可再次使用
    assert len((await place_order(buyer, event, quantity=3))["items"]) == 3


async def test_seat_changes_are_recorded_as_events(api, worker, sql):
    """每次變更都在同一個 transaction 寫入事件，尚未編號。"""
    buyer = await sign_in(api)
    event = await create_published(api, buyer, seats=2)
    seats = await seat_ids(sql, event)
    order = await place_order(buyer, event, quantity=2)
    await let_hold_expire(sql, order)
    await run_task(worker, TASK)
    rows = await sql.fetch(
        "SELECT event_id, seq, seat_id, status, seat_version FROM seat_events ORDER BY id"
    )
    assert [tuple(row) for row in rows] == [
        (event["id"], None, seat, status, version)
        for status, version in (("held", 2), ("available", 3))
        for seat in seats
    ]


async def test_expiry_is_logged_with_the_request_that_created_the_order(api, worker, sql):
    """M13：背景工作沿用建立訂單的請求編號。"""
    buyer = await sign_in(api)
    response = await request_order(buyer, await create_published(api, buyer))
    order = response.json()
    await let_hold_expire(sql, order)
    await run_task(worker, TASK)
    await worker.logs.flush()
    row = await sql.fetchrow("SELECT * FROM service_logs WHERE event = 'order_expired'")
    assert (row["service"], row["request_id"]) == ("worker", response.headers["X-Request-ID"])
    assert json.loads(row["payload"]) == {"order_id": order["id"], "event_id": order["event"]["id"]}


async def test_one_failing_order_does_not_block_the_others(api, worker, sql):
    """資料異常的訂單持續失敗時，其他訂單仍須釋放。失敗的日誌帶有該訂單的請求編號。"""
    first, second = await sign_in(api), await sign_in(api)
    event = await create_published(api, first)
    broken = await request_order(first, event)
    healthy = await place_order(second, event)
    # 額度少於訂單的張數，釋放時會違反資料庫的限制
    await sql.execute("UPDATE purchase_quotas SET seat_count = 0 WHERE user_id = $1", first.user.id)
    await let_hold_expire(sql, broken.json())
    await let_hold_expire(sql, healthy)
    assert await run_task(worker, TASK) is False
    statuses = await sql.fetch("SELECT status FROM orders ORDER BY id")
    assert [row["status"] for row in statuses] == ["pending_payment", "expired"]
    await worker.logs.flush()
    row = await sql.fetchrow("SELECT * FROM service_logs WHERE event = 'worker_task_failed'")
    assert row["request_id"] == broken.headers["X-Request-ID"]
    assert "purchase_quotas_seat_count_check" in row["payload"]

    await sql.execute("UPDATE purchase_quotas SET seat_count = 1 WHERE user_id = $1", first.user.id)
    await run_task(worker, TASK)
    assert await sql.fetchval("SELECT count(*) FROM orders WHERE status = 'expired'") == 2


async def test_polling_reads_only_overdue_orders(api):
    """每次輪詢都執行，不可讀過所有尚未到期的訂單。"""
    async with api.runtime.db.transaction() as connection:
        await connection.exec_driver_sql("SET LOCAL enable_seqscan = off")
        plan = await connection.scalars(text(f"EXPLAIN {LIST_OVERDUE}"), {"limit": 1})
        assert any("Index Cond: (hold_expires_at" in line for line in plan)


async def test_backlog_is_processed_without_waiting(api, worker, sql, monkeypatch):
    """worker 停止一段時間後累積的訂單，一批處理完立即處理下一批。"""
    monkeypatch.setattr("app.modules.orders.expiry.BATCH_SIZE", 2)
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    orders = [await place_order(buyer, event) for _ in range(3)]
    for order in orders:
        await let_hold_expire(sql, order)
    assert await run_task(worker, TASK) is True
    assert await run_task(worker, TASK) is False
    assert await sql.fetchval("SELECT count(*) FROM orders WHERE status = 'expired'") == 3
