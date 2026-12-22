"""付款、回呼與逾時同時發生（DESIGN.md「同時發生時的處理」）。"""

import asyncio
from collections import Counter

import pytest

from app.core.checkpoints import Checkpoint, pause_at
from tests.support.accounts import sign_in
from tests.support.api import make_settings, running_api, warm_up
from tests.support.database import wait_until_blocked
from tests.support.events import create_published
from tests.support.orders import let_hold_expire, outcome, place_order, sign_in_many
from tests.support.payments import (
    FakePaymentGateway,
    request_payment,
    send_callback,
    start_payment,
    use_gateway,
)
from tests.support.worker import run_task, running_worker

pytestmark = pytest.mark.usefixtures("consistent_data")

EXPIRY = "release_expired_orders"


@pytest.fixture
def gateway(api):
    fake = FakePaymentGateway()
    use_gateway(api, fake)
    return fake


@pytest.fixture
async def worker(database_url):
    async with running_worker(database_url) as runtime:
        yield runtime


@pytest.fixture
async def order(api, gateway):
    buyer = await sign_in(api)
    return await place_order(buyer, await create_published(api, buyer), quantity=2) | {
        "buyer": buyer
    }


async def statuses(sql) -> tuple[str, str]:
    row = await sql.fetchrow(
        "SELECT orders.status AS o, payments.status AS p FROM orders JOIN payments"
        " ON payments.order_id = orders.id"
    )
    return row["o"], row["p"]


async def test_order_is_charged_once(api, gateway, order, sql):
    """重複按下付款時，只有一筆送往金流服務。"""
    await warm_up(api)
    responses = await asyncio.gather(*(request_payment(order["buyer"], order) for _ in range(10)))
    assert Counter(map(outcome, responses)) == {"202": 1, "payment_in_progress": 9}
    assert len(gateway.created) == 1


async def test_duplicate_callbacks_at_the_same_time(database_url, sql):
    settings = make_settings(database_url)
    async with running_api(settings) as first, running_api(settings) as second:
        use_gateway(first, FakePaymentGateway())
        buyer = await sign_in(first)
        event = await create_published(first, buyer)
        order = await start_payment(buyer, await place_order(buyer, event, quantity=2))
        await warm_up(first, second)
        responses = await asyncio.gather(
            *(send_callback(api.client, order) for _ in range(10) for api in (first, second))
        )
    assert {response.status_code for response in responses} == {200}
    assert await statuses(sql) == ("paid", "succeeded")
    assert await sql.fetchval("SELECT count(*) FROM seat_events WHERE status = 'sold'") == 2


async def test_callback_during_the_payment_request(api, gateway, order):
    """結果可能在付款請求回應之前就送達，兩者不可互相等待。"""
    results = []

    async def call_back(payment_id: int) -> None:
        paying = order | {"payment": {"id": payment_id}}
        results.append(await send_callback(api.client, paying))

    gateway.on_call = call_back
    async with asyncio.timeout(5):
        response = await start_payment(order["buyer"], order)
    assert results[0].status_code == 200
    assert response["status"] == "paid"


async def test_payment_result_first_then_expiry(api, order, worker, sql):
    """付款結果在期限內取得鎖：訂單成立，同時執行的逾時釋放跳過此訂單。"""
    order |= await start_payment(order["buyer"], order)
    with pause_at(Checkpoint.PAYMENT_RESULT_LOCKED) as gate:
        callback = asyncio.create_task(send_callback(api.client, order))
        await gate.reached()
        # 判斷之後才到期。此時訂單已被鎖定，只能由另一個連線等待
        expiring = asyncio.create_task(let_hold_expire(sql, order))
        await asyncio.sleep(0.05)
        await run_task(worker, EXPIRY)
        gate.release()
        assert (await callback).status_code == 200
        await expiring
    await run_task(worker, EXPIRY)
    assert await statuses(sql) == ("paid", "succeeded")


async def test_expiry_first_then_payment_result(api, order, worker, sql):
    """逾時先取得鎖：付款結果等待後改為退款，座位不可再標示為已售出。"""
    order |= await start_payment(order["buyer"], order)
    await let_hold_expire(sql, order)
    with pause_at(Checkpoint.ORDER_EXPIRY_LOCKED) as gate:
        releasing = asyncio.create_task(run_task(worker, EXPIRY))
        await gate.reached()
        callback = asyncio.create_task(send_callback(api.client, order))
        await wait_until_blocked(sql)
        gate.release()
        await releasing
        assert (await callback).status_code == 200
    assert await statuses(sql) == ("expired", "refund_pending")
    assert await sql.fetchval("SELECT count(*) FROM seats WHERE status = 'available'") == 4


@pytest.mark.parametrize("operation", ["callback", "payment"])
async def test_time_spent_waiting_for_the_lock_counts(api, order, sql, operation):
    """期限在等待鎖的期間到達時，必須以取得鎖之後的時間判斷。"""
    if operation == "callback":
        order |= await start_payment(order["buyer"], order)
    async with sql.transaction():
        await sql.execute("SELECT FROM orders FOR UPDATE")
        if operation == "callback":
            waiting = asyncio.create_task(send_callback(api.client, order))
        else:
            waiting = asyncio.create_task(request_payment(order["buyer"], order))
        # 同一個連線的 transaction 內也能查詢其他連線的狀態
        await wait_until_blocked(sql)
        # 期限晚於請求開始的時間，但早於取得鎖的時間
        await sql.execute("UPDATE orders SET hold_expires_at = clock_timestamp()")
    if operation == "callback":
        assert outcome(await waiting) == "200"
        assert await statuses(sql) == ("expired", "refund_pending")
    else:
        assert outcome(await waiting) == "order_expired"


async def test_results_and_expiry_compete(api, gateway, worker, sql):
    """大量付款結果與逾時同時處理：每筆訂單不是成立，就是逾時並退款。"""
    event = await create_published(api, await sign_in(api), seats=40)
    buyers = await sign_in_many(20, api)
    orders = [await start_payment(b, await place_order(b, event, quantity=2)) for b in buyers]
    await warm_up(api)
    # 前 5 筆已到期，最後 5 筆不會到期，其餘在處理期間陸續到期
    await sql.execute("""
        UPDATE orders SET hold_expires_at = clock_timestamp() + CASE
            WHEN id <= 5 THEN interval '0' WHEN id > 15 THEN interval '1 minute'
            ELSE id * interval '5 milliseconds'
        END
    """)

    async def keep_expiring() -> None:
        for _ in range(20):
            await run_task(worker, EXPIRY)
            await asyncio.sleep(0.005)

    async def call_back(index: int, order: dict) -> int:
        await asyncio.sleep(index * 0.004)
        return (await send_callback(api.client, order)).status_code

    results = await asyncio.gather(
        *(call_back(index, order) for index, order in enumerate(orders)), keep_expiring()
    )
    assert set(results[:-1]) == {200}
    rows = await sql.fetch(
        "SELECT orders.status AS o, payments.status AS p, count(*) FROM orders JOIN payments"
        " ON payments.order_id = orders.id GROUP BY 1, 2"
    )
    assert {(row["o"], row["p"]) for row in rows} == {
        ("paid", "succeeded"),
        ("expired", "refund_pending"),
    }
