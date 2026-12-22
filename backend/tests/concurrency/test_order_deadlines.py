"""鎖位期限剛好在等待鎖或處理途中到達。

等待期間訂單必須鎖住且不被修改，無法以 SQL 將期限改到過去，因此這裡是少數等待真實時間（0.5 秒）的
測試。
"""

import asyncio

import pytest

from app.core.checkpoints import Checkpoint, pause_at
from tests.support.accounts import sign_in
from tests.support.database import wait_until_blocked
from tests.support.events import create_published
from tests.support.orders import cancel_order, outcome, place_order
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


@pytest.mark.parametrize("operation", ["callback", "payment", "cancellation"])
async def test_deadline_passes_while_waiting_for_an_unchanged_order(api, sql, operation):
    """持有鎖的一方沒有修改訂單時，PostgreSQL 不會重新計算等待前的結果。

    鎖定與讀取時間若合為同一個敘述，得到的是開始等待之前的時間，已過期限的訂單會被當成有效。
    其他檔案的 test_time_spent_waiting_for_the_lock_counts 在等待期間修改了訂單，會觸發重新計算，
    因此無法發現這個錯誤。
    """
    use_gateway(api, FakePaymentGateway())
    buyer = await sign_in(api)
    order = await place_order(buyer, await create_published(api, buyer), quantity=2)
    if operation == "callback":
        order = await start_payment(buyer, order)
    await sql.execute("UPDATE orders SET hold_expires_at = clock_timestamp() + interval '500 ms'")
    async with sql.transaction():
        await sql.execute("SELECT FROM orders FOR UPDATE")
        request = {
            "callback": lambda: send_callback(api.client, order),
            "payment": lambda: request_payment(buyer, order),
            "cancellation": lambda: cancel_order(buyer, order),
        }[operation]
        waiting = asyncio.create_task(request())
        await wait_until_blocked(sql)
        # 確認開始等待時確實尚未到期，否則這個測試沒有測到等待的時間
        assert await sql.fetchval("SELECT hold_expires_at > clock_timestamp() FROM orders")
        await sql.execute("""
            SELECT pg_sleep(greatest(0, extract(epoch FROM hold_expires_at - clock_timestamp())))
            FROM orders
        """)
    if operation == "callback":
        assert outcome(await waiting) == "200"
        row = await sql.fetchrow(
            "SELECT orders.status AS o, payments.status AS p FROM orders JOIN payments"
            " ON payments.order_id = orders.id"
        )
        assert (row["o"], row["p"]) == ("expired", "refund_pending")
    else:
        assert outcome(await waiting) == "order_expired"


async def test_order_paid_after_being_listed_is_not_released(api, database_url, sql):
    """付款結果在期限內取得鎖，但在期限之後才提交，此時 worker 已將訂單列為逾時。

    額度與座位仍屬於這筆訂單，因此資料庫的限制與張數檢查都擋不住，只有重新確認狀態能避免
    已付款的座位被釋放。
    """
    use_gateway(api, FakePaymentGateway())
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    order = await start_payment(buyer, await place_order(buyer, event, quantity=2))
    async with running_worker(database_url) as worker:
        with (
            pause_at(Checkpoint.PAYMENT_RESULT_LOCKED) as paying,
            pause_at(Checkpoint.ORDER_EXPIRY_LISTED) as listed,
        ):
            # 付款結果鎖定訂單時尚未到期，提交前才到期
            await sql.execute(
                "UPDATE orders SET hold_expires_at = clock_timestamp() + interval '500 ms'"
            )
            callback = asyncio.create_task(send_callback(api.client, order))
            await paying.reached()
            # 確認鎖定時確實尚未到期，否則付款結果會判斷為逾時，沒有測到這個情況
            assert await sql.fetchval("SELECT hold_expires_at > clock_timestamp() FROM orders")
            await sql.execute("""
                SELECT pg_sleep(
                    greatest(0, extract(epoch FROM hold_expires_at - clock_timestamp()))
                ) FROM orders
            """)
            releasing = asyncio.create_task(run_task(worker, EXPIRY))
            await listed.reached()
            paying.release()
            assert (await callback).status_code == 200
            assert await sql.fetchval("SELECT status FROM orders") == "paid"
            listed.release()
            await releasing
    status = await sql.fetchval("SELECT status FROM orders")
    sold = await sql.fetchval("SELECT count(*) FROM seats WHERE status = 'sold'")
    assert (status, sold) == ("paid", 2)
