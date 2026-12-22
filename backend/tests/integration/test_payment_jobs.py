"""背景工作主動查詢付款結果與執行退款（B20、B21）。"""

from datetime import timedelta

import pytest
import time_machine
from sqlalchemy import text

from app.modules.payments.jobs import SELECT_DUE
from tests.support.accounts import sign_in
from tests.support.events import create_published
from tests.support.orders import cancel_order, let_hold_expire, place_order
from tests.support.payments import (
    FakePaymentGateway,
    pay,
    request_payment,
    send_callback,
    start_payment,
    use_gateway,
    with_gateway,
)
from tests.support.worker import run_task, running_worker

pytestmark = pytest.mark.usefixtures("consistent_data")

QUERY, REFUND, EXPIRY = "query_payment_results", "refund_payments", "release_expired_orders"


@pytest.fixture
def gateway(api):
    fake = FakePaymentGateway()
    use_gateway(api, fake)
    return fake


@pytest.fixture
async def worker(database_url, gateway):
    async with running_worker(database_url) as runtime:
        yield with_gateway(runtime, gateway)


@pytest.fixture
async def buyer(api):
    return await sign_in(api)


@pytest.fixture
async def order(api, buyer, gateway):
    return await place_order(buyer, await create_published(api, buyer), quantity=2)


async def make_due(sql) -> None:
    await sql.execute(
        "UPDATE payments SET next_attempt_at = now() - interval '1 second'"
        " WHERE next_attempt_at IS NOT NULL"
    )


async def statuses(sql) -> list[tuple[str, str]]:
    rows = await sql.fetch(
        "SELECT orders.status AS o, payments.status AS p FROM orders"
        " JOIN payments ON payments.order_id = orders.id ORDER BY payments.id"
    )
    return [(row["o"], row["p"]) for row in rows]


async def seconds_until_next_attempt(sql) -> int:
    return round(
        await sql.fetchval(
            "SELECT extract(epoch FROM next_attempt_at - clock_timestamp()) FROM payments"
        )
    )


# 查詢付款結果


@pytest.mark.parametrize("hours", [-1, 0, 1])
@pytest.mark.parametrize(
    ("result", "expected"),
    [("succeeded", ("paid", "succeeded")), ("failed", ("pending_payment", "failed"))],
)
async def test_missing_callback_is_replaced_by_a_query(
    gateway, worker, buyer, order, sql, result, expected, hours
):
    """應用程式的時鐘偏移一小時，查詢的時機與結果必須不變。"""
    gateway.result = result
    now = await sql.fetchval("SELECT now()")
    with time_machine.travel(now + timedelta(hours=hours), tick=True):
        response = await request_payment(buyer, order)
        # 未超過 10 秒時不查詢，先等待回呼
        assert await seconds_until_next_attempt(sql) == 10
        await run_task(worker, QUERY)
        assert gateway.queried == []
        await make_due(sql)
        await run_task(worker, QUERY)
    payment_id = response.json()["payment"]["id"]
    # 沿用付款請求的編號（M13）
    assert gateway.queried == [(payment_id, response.headers["X-Request-ID"])]
    assert await statuses(sql) == [expected]
    # 已有結果，不再查詢
    await run_task(worker, QUERY)
    assert len(gateway.queried) == 1


async def test_query_continues_after_the_order_expired(gateway, worker, buyer, order, sql):
    """B21：訂單逾時後仍繼續查詢，得知付款成功時退款。"""
    await start_payment(buyer, order)
    await let_hold_expire(sql, order)
    await run_task(worker, EXPIRY)
    assert await statuses(sql) == [("expired", "processing")]
    await make_due(sql)
    await run_task(worker, QUERY)
    assert await statuses(sql) == [("expired", "refund_pending")]
    await run_task(worker, REFUND)
    assert await statuses(sql) == [("expired", "refunded")]


async def test_unanswered_query_is_repeated_later(gateway, worker, buyer, order, sql):
    await start_payment(buyer, order)
    await make_due(sql)
    gateway.fail = True
    for _ in range(2):
        # 第二次執行時尚未到下次查詢的時間
        await run_task(worker, QUERY)
    assert len(gateway.queried) == 1
    assert await statuses(sql) == [("payment_processing", "processing")]
    assert await seconds_until_next_attempt(sql) == 10
    gateway.fail = False
    await make_due(sql)
    await run_task(worker, QUERY)
    assert await statuses(sql) == [("paid", "succeeded")]


@pytest.mark.parametrize("task", [QUERY, REFUND])
async def test_claim_is_committed_before_calling_the_payment_service(
    gateway, worker, buyer, order, sql, task
):
    """呼叫期間不持有任何鎖，且已將下次執行的時間往後延，其他 worker 不會同時處理。"""
    if task == QUERY:
        await start_payment(buyer, order)
        await make_due(sql)
    else:
        await pay(buyer, order)
        await cancel_order(buyer, order)
    checked = []

    async def check(_: int) -> None:
        await sql.execute("SELECT FROM payments FOR UPDATE NOWAIT")
        await sql.execute("SELECT FROM orders FOR UPDATE NOWAIT")
        checked.append(await seconds_until_next_attempt(sql))

    gateway.on_call = check
    await run_task(worker, task)
    assert checked == [10]


# 退款


async def test_cancelled_order_is_refunded(gateway, worker, buyer, order, sql):
    paying = (await request_payment(buyer, order)).json()
    await send_callback(buyer.client, paying)
    await run_task(worker, REFUND)
    assert gateway.refunded == []
    await cancel_order(buyer, order)
    # 立即執行，不需等待
    for _ in range(2):
        await run_task(worker, REFUND)
    request_id = await sql.fetchval("SELECT request_id FROM payments")
    assert gateway.refunded == [(paying["payment"]["id"], request_id)]
    assert await statuses(sql) == [("cancelled", "refunded")]
    shown = (await buyer.client.get(f"/orders/{order['id']}")).json()
    assert shown["payment"] == {"id": paying["payment"]["id"], "status": "refunded"}


async def test_failed_refund_is_retried_with_increasing_delays(gateway, worker, buyer, order, sql):
    """B20：持續重試，間隔由 10 秒開始加倍，最長 5 分鐘。不影響訂單。"""
    await pay(buyer, order)
    await cancel_order(buyer, order)
    requested_at = await sql.fetchval("SELECT refund_requested_at FROM payments")
    gateway.fail = True
    delays = []
    for _ in range(7):
        await run_task(worker, REFUND)
        delays.append(await seconds_until_next_attempt(sql))
        await make_due(sql)
    assert delays == [10, 20, 40, 80, 160, 300, 300]
    # 長時間失敗後計算間隔時不可溢位
    await sql.execute("UPDATE payments SET refund_attempts = 100000")
    await run_task(worker, REFUND)
    assert await seconds_until_next_attempt(sql) == 300
    assert await statuses(sql) == [("cancelled", "refund_pending")]
    # 開始等待的時間不變，才能計算已等待多久
    assert await sql.fetchval("SELECT refund_requested_at FROM payments") == requested_at
    gateway.fail = False
    await make_due(sql)
    await run_task(worker, REFUND)
    assert await statuses(sql) == [("cancelled", "refunded")]


# 共同


async def test_jobs_are_logged_with_the_payment_request(gateway, worker, buyer, order, sql):
    response = await request_payment(buyer, order)
    await let_hold_expire(sql, order)
    await make_due(sql)
    await run_task(worker, QUERY)
    gateway.fail = True
    await run_task(worker, REFUND)
    gateway.fail = False
    await make_due(sql)
    await run_task(worker, REFUND)
    await worker.logs.flush()
    rows = await sql.fetch(
        "SELECT event FROM service_logs WHERE service = 'worker' AND request_id = $1 ORDER BY id",
        response.headers["X-Request-ID"],
    )
    assert [row["event"] for row in rows] == [
        "payment_succeeded",
        "payment_refund_failed",
        "payment_refunded",
    ]


async def test_polling_reads_only_due_payments(api):
    async with api.runtime.db.transaction() as connection:
        await connection.exec_driver_sql("SET LOCAL enable_seqscan = off")
        plan = await connection.scalars(
            text(f"EXPLAIN {SELECT_DUE}"), {"status": "processing", "limit": 1}
        )
        assert any("Index Cond:" in line and "next_attempt_at <= now()" in line for line in plan)
