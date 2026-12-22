"""取消訂單（B3、B6～B8、B10、B31、E9、A11、A12）。"""

import json
from datetime import timedelta

import pytest
import time_machine

from app.modules.auth.roles import Role
from tests.support.accounts import sign_in
from tests.support.events import create_published
from tests.support.orders import (
    cancel_order,
    let_hold_expire,
    outcome,
    place_order,
    seat_ids,
    snapshot,
)
from tests.support.payments import (
    FakePaymentGateway,
    pay,
    request_payment,
    send_callback,
    start_payment,
    use_gateway,
)

pytestmark = pytest.mark.usefixtures("consistent_data")


@pytest.fixture(autouse=True)
def gateway(api):
    fake = FakePaymentGateway()
    use_gateway(api, fake)
    return fake


@pytest.fixture
async def buyer(api):
    return await sign_in(api)


@pytest.fixture
async def event(api, buyer):
    return await create_published(api, buyer)


async def test_cancelling_an_unpaid_order(api, buyer, event, sql):
    seats = await seat_ids(sql, event)
    order = await place_order(buyer, event, seats=seats)
    response = await cancel_order(buyer, order)
    assert response.status_code == 200
    cancelled = response.json()
    assert cancelled["status"] == "cancelled"
    unchanged = order.keys() - {"status", "server_time"}
    assert {key: cancelled[key] for key in unchanged} == {key: order[key] for key in unchanged}
    # 座位與額度都已恢復，其他人與本人都可再次購買
    await place_order(await sign_in(api), event, seats=seats[:2])
    await place_order(buyer, event, seats=seats[2:])


async def test_cancelling_after_a_failed_payment(buyer, event, sql):
    order = await start_payment(buyer, await place_order(buyer, event))
    await send_callback(buyer.client, order, "failed")
    cancelled = (await cancel_order(buyer, order)).json()
    # 沒有收款，因此不需退款
    assert (cancelled["status"], cancelled["payment"]["status"]) == ("cancelled", "failed")


async def test_cancelling_a_paid_order_requests_a_full_refund(api, buyer, event, sql):
    """B8：退款包含服務費。座位與額度立即釋放，不等待退款完成（B20）。"""
    seats = await seat_ids(sql, event)
    order = await place_order(buyer, event, seats=seats)
    await pay(buyer, order)
    cancelled = (await cancel_order(buyer, order)).json()
    assert (cancelled["status"], cancelled["payment"]["status"]) == ("cancelled", "refund_pending")
    payment = await sql.fetchrow("SELECT * FROM payments")
    assert payment["amount"] == order["total"]
    assert payment["refund_requested_at"] is not None
    await place_order(await sign_in(api), event, seats=seats)


@pytest.mark.parametrize("hours", [-1, 0, 1])
async def test_cancelling_after_the_sale_ended(api, buyer, event, sql, hours):
    """E9：未付款可取消；已付款只有 Admin 能取消。應用程式的時鐘偏移一小時，結果必須不變。"""
    unpaid, paid = await place_order(buyer, event), await place_order(buyer, event)
    await pay(buyer, paid)
    now = await sql.fetchval("SELECT now()")
    with time_machine.travel(now + timedelta(hours=hours), tick=True):
        await sql.execute("UPDATE events SET sale_ends_at = now()")
        before = await snapshot(sql)
        response = await cancel_order(buyer, paid)
        assert (response.status_code, outcome(response)) == (409, "cancellation_not_allowed")
        assert await snapshot(sql) == before
        assert (await cancel_order(buyer, unpaid)).json()["status"] == "cancelled"
        cancelled = (await cancel_order(await sign_in(api, Role.ADMIN), paid)).json()
        assert (cancelled["status"], cancelled["payment"]["status"]) == (
            "cancelled",
            "refund_pending",
        )
        assert cancelled["user"]["id"] == buyer.user.id


@pytest.mark.parametrize("hours", [-1, 0, 1])
async def test_paid_order_can_be_cancelled_until_the_sale_ends(buyer, event, sql, hours):
    order = await place_order(buyer, event)
    await pay(buyer, order)
    now = await sql.fetchval("SELECT now()")
    with time_machine.travel(now + timedelta(hours=hours), tick=True):
        await sql.execute("UPDATE events SET sale_ends_at = now() + interval '1 minute'")
        assert (await cancel_order(buyer, order)).status_code == 200


async def test_order_cannot_be_cancelled_during_payment(api, buyer, event, sql):
    """B3、A12：Admin 也必須等待付款結果。"""
    order = await start_payment(buyer, await place_order(buyer, event))
    before = await snapshot(sql)
    for account in (buyer, await sign_in(api, Role.ADMIN)):
        response = await cancel_order(account, order)
        assert (response.status_code, outcome(response)) == (409, "payment_in_progress")
    assert await snapshot(sql) == before


@pytest.mark.parametrize("hours", [-1, 0, 1])
@pytest.mark.parametrize("paying", [False, True])
async def test_overdue_order_cannot_be_cancelled(buyer, event, sql, paying, hours):
    """已過期限一律算逾時，付款處理中也相同。只回覆錯誤，不變更訂單（B31）。"""
    order = await place_order(buyer, event)
    if paying:
        order = await start_payment(buyer, order)
    now = await sql.fetchval("SELECT now()")
    with time_machine.travel(now + timedelta(hours=hours), tick=True):
        await let_hold_expire(sql, order)
        before = await snapshot(sql)
        assert outcome(await cancel_order(buyer, order)) == "order_expired"
        assert await snapshot(sql) == before
        # 同一人再次下單時轉為逾時，之後的結果相同
        await place_order(buyer, event)
        assert outcome(await cancel_order(buyer, order)) == "order_expired"


@pytest.mark.parametrize("paid", [False, True])
async def test_cancelling_again_changes_nothing(api, buyer, event, sql, paid):
    order = await place_order(buyer, event)
    if paid:
        await pay(buyer, order)
    first = await cancel_order(buyer, order)
    before = await snapshot(sql)
    # 售票結束後重送也相同
    await sql.execute("UPDATE events SET sale_ends_at = now()")
    for account in (buyer, await sign_in(api, Role.ADMIN)):
        response = await cancel_order(account, order)
        assert response.status_code == 200
        again = response.json()
        for name in ("server_time", "event"):
            again[name] = first.json()[name]
        assert again == first.json()
    assert await snapshot(sql) == before


async def test_cancelled_order_cannot_be_paid(buyer, event):
    order = await place_order(buyer, event)
    await cancel_order(buyer, order)
    response = await request_payment(buyer, order)
    assert (response.status_code, outcome(response)) == (409, "order_state_conflict")
    assert response.json()["error"]["details"] == {"status": "cancelled"}


async def test_who_can_cancel(api, buyer, event, sql):
    order = await place_order(buyer, event)
    assert outcome(await cancel_order(await sign_in(api), order)) == "not_found"
    assert outcome(await cancel_order(buyer, {"id": 999_999})) == "not_found"
    assert (await cancel_order(await sign_in(api, Role.ADMIN), order)).status_code == 200


async def test_only_the_actual_cancellation_is_logged(api, buyer, event, sql):
    order = await place_order(buyer, event)
    payment_id = (await pay(buyer, order))["payment"]["id"]
    for _ in range(2):
        await cancel_order(buyer, order)
    await api.runtime.logs.flush()
    rows = await sql.fetch("SELECT payload FROM service_logs WHERE event = 'order_cancelled'")
    assert [json.loads(row["payload"]) for row in rows] == [
        {"order_id": order["id"], "event_id": event["id"], "refunding_payment_id": payment_id}
    ]
