"""多個 worker 同時查詢與退款，以及與回呼同時發生。"""

import asyncio
from collections import Counter

import pytest

from tests.support.accounts import sign_in
from tests.support.api import warm_up
from tests.support.events import create_published
from tests.support.orders import cancel_order, place_order, sign_in_many
from tests.support.payments import (
    FakePaymentGateway,
    pay,
    send_callback,
    start_payment,
    use_gateway,
    with_gateway,
)
from tests.support.worker import run_task, running_worker

pytestmark = pytest.mark.usefixtures("consistent_data")

QUERY, REFUND = "query_payment_results", "refund_payments"


@pytest.fixture
def gateway(api):
    fake = FakePaymentGateway()
    use_gateway(api, fake)
    return fake


@pytest.fixture
async def workers(database_url, gateway, sql):
    async with running_worker(database_url) as first, running_worker(database_url) as second:
        yield with_gateway(first, gateway), with_gateway(second, gateway)
    failures = await sql.fetch(
        "SELECT payload FROM service_logs WHERE event = 'worker_task_failed'"
    )
    assert failures == []


@pytest.fixture
async def orders(api, gateway):
    """15 位使用者各一筆 2 張的訂單，連同其帳號。"""
    event = await create_published(api, await sign_in(api), seats=30)
    buyers = await sign_in_many(15, api)
    return [(buyer, await place_order(buyer, event, quantity=2)) for buyer in buyers]


async def make_due(sql) -> None:
    await sql.execute(
        "UPDATE payments SET next_attempt_at = now() WHERE next_attempt_at IS NOT NULL"
    )


async def connect_all(*runtimes) -> None:
    """先建立連線，兩個 worker 才會真的同時開始。"""
    await asyncio.gather(*(runtime.db.ping() for runtime in runtimes for _ in range(5)))


async def test_each_payment_is_queried_by_one_worker(gateway, workers, orders, sql):
    for buyer, order in orders:
        await start_payment(buyer, order)
    await make_due(sql)
    await connect_all(*workers)
    await asyncio.gather(*(run_task(worker, QUERY) for worker in workers))
    assert set(Counter(payment_id for payment_id, _ in gateway.queried).values()) == {1}
    assert len(gateway.queried) == 15
    assert await sql.fetchval("SELECT count(*) FROM orders WHERE status = 'paid'") == 15


async def test_each_refund_is_requested_by_one_worker(gateway, workers, orders, sql):
    for buyer, order in orders:
        await pay(buyer, order)
        await cancel_order(buyer, order)
    await connect_all(*workers)
    await asyncio.gather(*(run_task(worker, REFUND) for worker in workers))
    assert set(Counter(payment_id for payment_id, _ in gateway.refunded).values()) == {1}
    assert await sql.fetchval("SELECT count(*) FROM payments WHERE status = 'refunded'") == 15


async def test_query_and_callback_take_effect_once(api, gateway, workers, orders, sql):
    """回呼在主動查詢期間送達：兩者使用同一段處理，只有一方生效。"""
    paying = [await start_payment(buyer, order) for buyer, order in orders]
    await make_due(sql)
    await warm_up(api)
    await connect_all(*workers)
    responses, *_ = await asyncio.gather(
        asyncio.gather(*(send_callback(api.client, order) for order in paying)),
        *(run_task(worker, QUERY) for worker in workers),
    )
    assert {response.status_code for response in responses} == {200}
    assert await sql.fetchval("SELECT count(*) FROM seat_events WHERE status = 'sold'") == 30
    assert await sql.fetchval("SELECT count(*) FROM payments WHERE status = 'succeeded'") == 15
