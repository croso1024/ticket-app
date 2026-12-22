"""取消與付款、逾時同時發生（DESIGN.md「同時發生時的處理」）。"""

import asyncio
import random
from collections import Counter

import pytest

from app.core.checkpoints import Checkpoint, pause_at
from tests.support.accounts import sign_in
from tests.support.api import warm_up
from tests.support.database import wait_until_blocked
from tests.support.events import create_published
from tests.support.orders import (
    cancel_order,
    let_hold_expire,
    outcome,
    place_order,
    sign_in_many,
)
from tests.support.payments import (
    FakePaymentGateway,
    pay,
    request_payment,
    send_callback,
    start_payment,
    use_gateway,
)
from tests.support.worker import run_task, running_worker

pytestmark = pytest.mark.usefixtures("consistent_data")

EXPIRY = "release_expired_orders"


@pytest.fixture(autouse=True)
def gateway(api):
    fake = FakePaymentGateway()
    use_gateway(api, fake)
    return fake


@pytest.fixture
async def worker(database_url, sql):
    async with running_worker(database_url) as runtime:
        yield runtime
    failures = await sql.fetch(
        "SELECT payload FROM service_logs WHERE event = 'worker_task_failed'"
    )
    assert failures == []


@pytest.fixture
async def buyer(api):
    return await sign_in(api)


@pytest.fixture
async def order(api, buyer):
    return await place_order(buyer, await create_published(api, buyer), quantity=2)


async def released_events(sql) -> int:
    return await sql.fetchval("SELECT count(*) FROM seat_events WHERE status = 'available'")


@pytest.mark.parametrize("paid", [False, True])
async def test_simultaneous_cancellations_take_effect_once(api, buyer, order, sql, paid):
    if paid:
        await pay(buyer, order)
    await warm_up(api)
    responses = await asyncio.gather(*(cancel_order(buyer, order) for _ in range(10)))
    assert Counter(map(outcome, responses)) == {"200": 10}
    assert await released_events(sql) == 2


async def test_cancellation_and_payment_start(api, sql):
    """先取得鎖的一方成功，另一方被拒絕，不可兩者都成功。"""
    event = await create_published(api, await sign_in(api), seats=20)
    buyers = await sign_in_many(20, api)
    orders = [await place_order(buyer, event) for buyer in buyers]
    await warm_up(api)

    async def compete(buyer, order, cancel_first) -> tuple[str, str]:
        cancelling, paying = cancel_order(buyer, order), request_payment(buyer, order)
        if cancel_first:
            cancelled, paid = await asyncio.gather(cancelling, paying)
        else:
            paid, cancelled = await asyncio.gather(paying, cancelling)
        return outcome(cancelled), outcome(paid)

    results = await asyncio.gather(
        *(compete(b, o, i % 2) for i, (b, o) in enumerate(zip(buyers, orders, strict=True)))
    )
    assert set(results) <= {("200", "order_state_conflict"), ("payment_in_progress", "202")}


async def test_payment_result_first_then_cancellation(api, buyer, order, sql):
    """付款結果先處理時，視為取消已付款的訂單，必須退款。"""
    paying = await start_payment(buyer, order)
    with pause_at(Checkpoint.PAYMENT_RESULT_LOCKED) as gate:
        callback = asyncio.create_task(send_callback(api.client, paying))
        await gate.reached()
        cancelling = asyncio.create_task(cancel_order(buyer, order))
        await wait_until_blocked(sql)
        gate.release()
        assert (await callback).status_code == 200
        cancelled = (await cancelling).json()
    assert (cancelled["status"], cancelled["payment"]["status"]) == ("cancelled", "refund_pending")


async def test_cancellation_first_then_payment_result(api, buyer, order):
    """取消先到時依 B3 拒絕，之後的付款結果照常處理。"""
    paying = await start_payment(buyer, order)
    with pause_at(Checkpoint.ORDER_CANCEL_LOCKED) as gate:
        cancelling = asyncio.create_task(cancel_order(buyer, order))
        await gate.reached()
        callback = asyncio.create_task(send_callback(api.client, paying))
        await asyncio.sleep(0.05)
        assert not callback.done()
        gate.release()
        assert outcome(await cancelling) == "payment_in_progress"
        assert (await callback).status_code == 200
    assert (await buyer.client.get(f"/orders/{order['id']}")).json()["status"] == "paid"


async def test_expiry_first_then_cancellation(buyer, order, worker, sql):
    await let_hold_expire(sql, order)
    with pause_at(Checkpoint.ORDER_EXPIRY_LOCKED) as gate:
        releasing = asyncio.create_task(run_task(worker, EXPIRY))
        await gate.reached()
        cancelling = asyncio.create_task(cancel_order(buyer, order))
        await wait_until_blocked(sql)
        gate.release()
        await releasing
        assert outcome(await cancelling) == "order_expired"
    assert await released_events(sql) == 2


async def test_cancellation_first_then_expiry(buyer, order, worker, sql):
    """逾時釋放列出訂單後才取消：座位只釋放一次。"""
    with pause_at(Checkpoint.ORDER_CANCEL_LOCKED) as gate:
        cancelling = asyncio.create_task(cancel_order(buyer, order))
        await gate.reached()
        expiring = asyncio.create_task(let_hold_expire(sql, order))
        await asyncio.sleep(0.05)
        await run_task(worker, EXPIRY)
        gate.release()
        assert outcome(await cancelling) == "200"
        await expiring
    await run_task(worker, EXPIRY)
    assert await sql.fetchval("SELECT status FROM orders") == "cancelled"
    assert await released_events(sql) == 2


async def test_time_spent_waiting_for_the_lock_counts(buyer, order, sql):
    async with sql.transaction():
        await sql.execute("SELECT FROM orders FOR UPDATE")
        cancelling = asyncio.create_task(cancel_order(buyer, order))
        await wait_until_blocked(sql)
        await sql.execute("UPDATE orders SET hold_expires_at = clock_timestamp()")
    assert outcome(await cancelling) == "order_expired"


async def test_everything_competes(api, worker, sql):
    """付款、付款結果、取消、逾時與下單隨機交錯，結束後所有資料仍互相一致。"""
    event = await create_published(api, await sign_in(api), seats=12)
    buyers = await sign_in_many(10, api)
    await warm_up(api)
    # 固定的種子，失敗時可重現相同的操作
    rng = random.Random(20261224)
    seen: Counter[str] = Counter()

    async def act(buyer) -> None:
        for _ in range(6):
            key = str(rng.random())
            response = await buyer.client.post(
                "/orders",
                json={"event_id": event["id"], "zone_code": "A", "quantity": rng.randint(1, 3)},
                headers={"Idempotency-Key": key},
            )
            seen[outcome(response)] += 1
            if response.is_error:
                continue
            order = response.json()
            steps = [cancel_order(buyer, order), request_payment(buyer, order)]
            if rng.random() < 0.4:
                steps.append(let_expire(order))
            rng.shuffle(steps)
            for result in await asyncio.gather(*steps):
                if result is not None:
                    seen[outcome(result)] += 1
            latest = (await buyer.client.get(f"/orders/{order['id']}")).json()
            if latest["payment"] is not None:
                status = rng.choice(["succeeded", "failed"])
                callback, cancelled = await asyncio.gather(
                    send_callback(api.client, latest, status), cancel_order(buyer, latest)
                )
                assert callback.status_code == 200
                seen[outcome(cancelled)] += 1

    async def let_expire(order) -> None:
        async with worker.db.transaction() as connection:
            await connection.exec_driver_sql(
                "UPDATE orders SET hold_expires_at = clock_timestamp() WHERE id = $1",
                (order["id"],),
            )

    async def keep_expiring() -> None:
        while not finished.is_set():
            await run_task(worker, EXPIRY)
            await asyncio.sleep(0.002)

    finished = asyncio.Event()
    expiring = asyncio.create_task(keep_expiring())
    try:
        await asyncio.gather(*map(act, buyers))
    finally:
        finished.set()
        await expiring
    assert "internal_error" not in seen
    # 確認各種結果都真的發生過
    assert seen.keys() >= {"201", "202", "200", "payment_in_progress", "order_state_conflict"}
    statuses = {row["status"] for row in await sql.fetch("SELECT DISTINCT status FROM orders")}
    assert statuses >= {"cancelled", "expired"}
