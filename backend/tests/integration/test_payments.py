"""付款與金流回呼（B2～B5、B13、B31、A7、M13）。"""

import json
from datetime import datetime, timedelta

import pytest
import time_machine

from app.modules.auth.roles import Role
from app.modules.auth.service import set_active
from tests.support.accounts import sign_in
from tests.support.api import error_code
from tests.support.events import create_published
from tests.support.orders import let_hold_expire, outcome, place_order, seat_ids, snapshot
from tests.support.payments import (
    FakePaymentGateway,
    pay,
    request_payment,
    send_callback,
    signed,
    start_payment,
    use_gateway,
)

pytestmark = pytest.mark.usefixtures("consistent_data")


@pytest.fixture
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


async def current(account, order) -> dict:
    return (await account.client.get(f"/orders/{order['id']}")).json()


# 開始付款


async def test_starting_a_payment(api, gateway, buyer, event, sql):
    order = await place_order(buyer, event, quantity=2)

    async def check_committed_and_unlocked(payment_id: int) -> None:
        # 呼叫金流服務時必須已提交，且不持有任何鎖
        row = await sql.fetchrow(
            "SELECT status FROM payments WHERE id = $1 FOR UPDATE NOWAIT", payment_id
        )
        assert row["status"] == "processing"
        await sql.execute("SELECT FROM orders FOR UPDATE NOWAIT")

    gateway.on_call = check_committed_and_unlocked
    response = await request_payment(buyer, order)
    assert response.status_code == 202
    paying = response.json()
    payment_id = await sql.fetchval("SELECT id FROM payments")
    assert paying["payment"] == {"id": payment_id, "status": "processing"}
    unchanged = order.keys() - {"status", "payment", "server_time"}
    assert {key: paying[key] for key in unchanged} == {key: order[key] for key in unchanged}
    assert paying["status"] == "payment_processing"
    assert gateway.created == [(payment_id, 10080, response.headers["X-Request-ID"])]


async def test_unreachable_payment_service_still_accepts_the_payment(gateway, buyer, event):
    """結果由主動查詢補上（B21）。"""
    gateway.fail = True
    order = await start_payment(buyer, await place_order(buyer, event))
    assert (order["status"], order["payment"]["status"]) == ("payment_processing", "processing")


async def test_server_time_is_read_after_calling_the_payment_service(gateway, buyer, event, sql):
    """金流服務回應很慢時，若回傳等待之前的時間，前端的倒數會出現誤差（B24）。"""
    finished = []

    async def respond_slowly(_: int) -> None:
        finished.append(await sql.fetchval("SELECT clock_timestamp() FROM pg_sleep(0.1)"))

    gateway.on_call = respond_slowly
    order = await start_payment(buyer, await place_order(buyer, event))
    assert datetime.fromisoformat(order["server_time"]) >= finished[0]


async def test_who_can_pay(api, gateway, buyer, event, sql):
    order = await place_order(buyer, event)
    assert outcome(await request_payment(await sign_in(api), order)) == "not_found"
    # Admin 看得到此訂單，但不能代為付款
    assert outcome(await request_payment(await sign_in(api, Role.ADMIN), order)) == "forbidden"
    assert outcome(await request_payment(buyer, {"id": 999_999})) == "not_found"
    assert await sql.fetchval("SELECT count(*) FROM payments") == 0


async def test_order_can_be_paid_after_the_sale_ended(gateway, buyer, event, sql):
    """B13：已鎖定座位的訂單可付款到鎖位期限為止。"""
    order = await place_order(buyer, event)
    await sql.execute("UPDATE events SET sale_ends_at = now()")
    await pay(buyer, order)
    assert (await current(buyer, order))["status"] == "paid"


@pytest.mark.parametrize("hours", [-1, 0, 1])
async def test_overdue_order_cannot_be_paid(gateway, buyer, event, sql, hours):
    """B31：只回覆錯誤，不變更訂單。應用程式的時鐘偏移一小時，結果必須不變。"""
    order = await place_order(buyer, event)
    now = await sql.fetchval("SELECT now()")
    with time_machine.travel(now + timedelta(hours=hours), tick=True):
        await let_hold_expire(sql, order)
        before = await snapshot(sql)
        assert outcome(await request_payment(buyer, order)) == "order_expired"
        assert await snapshot(sql) == before
        await sql.execute(
            "UPDATE orders SET status = 'pending_payment',"
            " hold_expires_at = now() + interval '1 minute'"
        )
        assert (await request_payment(buyer, order)).status_code == 202
    assert len(gateway.created) == 1


async def test_payment_is_rejected_in_other_states(gateway, buyer, event):
    order = await place_order(buyer, event)
    processing = await start_payment(buyer, order)
    assert outcome(await request_payment(buyer, order)) == "payment_in_progress"
    await send_callback(buyer.client, processing)
    response = await request_payment(buyer, order)
    assert (response.status_code, outcome(response)) == (409, "order_state_conflict")
    assert response.json()["error"]["details"] == {"status": "paid"}
    assert len(gateway.created) == 1


# 付款結果


async def test_successful_payment(gateway, buyer, event, sql):
    order = await start_payment(buyer, await place_order(buyer, event, quantity=2))
    response = await send_callback(buyer.client, order)
    assert (response.status_code, response.json()) == (200, {})
    paid = await current(buyer, order)
    assert (paid["status"], paid["payment"]["status"]) == ("paid", "succeeded")
    rows = await sql.fetch("SELECT status, order_id FROM seats ORDER BY id")
    sold, available = ("sold", order["id"]), ("available", None)
    assert [tuple(row) for row in rows] == [sold, sold, available, available]


async def test_failed_payment_can_be_retried_within_the_same_hold(gateway, buyer, event, sql):
    """B5：座位保留到原本的期限，不延長。"""
    order = await place_order(buyer, event)
    first = await start_payment(buyer, order)
    assert (await send_callback(buyer.client, first, "failed")).status_code == 200
    failed = await current(buyer, order)
    assert (failed["status"], failed["payment"]["status"]) == ("pending_payment", "failed")
    assert failed["hold_expires_at"] == order["hold_expires_at"]
    second = await start_payment(buyer, order)
    assert second["payment"]["id"] != first["payment"]["id"]
    # 前一次付款的重複回呼不可影響這一次
    assert (await send_callback(buyer.client, first, "failed")).status_code == 200
    assert (await current(buyer, order))["status"] == "payment_processing"
    await send_callback(buyer.client, second)
    assert (await current(buyer, order))["status"] == "paid"


@pytest.mark.parametrize("hours", [-1, 0, 1])
@pytest.mark.parametrize(
    ("result", "payment_status"), [("succeeded", "refund_pending"), ("failed", "failed")]
)
async def test_result_after_the_deadline(gateway, buyer, event, sql, result, payment_status, hours):
    """B2：訂單一律逾時，成功的付款退款。判斷不依賴背景工作是否已執行（B23）。"""
    order = await start_payment(buyer, await place_order(buyer, event, quantity=2))
    now = await sql.fetchval("SELECT now()")
    with time_machine.travel(now + timedelta(hours=hours), tick=True):
        await let_hold_expire(sql, order)
        assert (await send_callback(buyer.client, order, result)).status_code == 200
    row = await sql.fetchrow("SELECT status FROM orders")
    assert row["status"] == "expired"
    after = await current(buyer, order)
    assert (after["status"], after["payment"]["status"]) == ("expired", payment_status)
    assert await sql.fetchval("SELECT count(*) FROM seats WHERE status = 'available'") == 4
    # 額度已恢復
    assert len((await place_order(buyer, event, quantity=4))["items"]) == 4


@pytest.mark.parametrize(
    ("result", "payment_status"), [("succeeded", "refund_pending"), ("failed", "failed")]
)
async def test_late_result_does_not_affect_the_new_owner(
    api, gateway, buyer, event, sql, result, payment_status
):
    """Q1 第 2 題：鎖位逾時後座位已售給別人，才收到前一位使用者的付款結果。"""
    [seat, *_] = await seat_ids(sql, event)
    late = await start_payment(buyer, await place_order(buyer, event, seats=[seat]))
    await let_hold_expire(sql, late)
    # 同一人再次下單時清理逾時的訂單，座位因此回流
    await place_order(buyer, event, quantity=1, seats=(await seat_ids(sql, event))[1:2])
    rival = await sign_in(api)
    order = await place_order(rival, event, seats=[seat])
    await pay(rival, order)

    assert (await send_callback(buyer.client, late, result)).status_code == 200
    assert (await current(rival, order))["status"] == "paid"
    row = await sql.fetchrow("SELECT status, order_id FROM seats WHERE id = $1", seat)
    assert tuple(row) == ("sold", order["id"])
    after = await current(buyer, late)
    assert (after["status"], after["payment"]["status"]) == ("expired", payment_status)


@pytest.mark.parametrize("overdue", [False, True])
@pytest.mark.parametrize("repeated", ["succeeded", "failed"])
async def test_repeated_results_change_nothing(gateway, buyer, event, sql, overdue, repeated):
    order = await start_payment(buyer, await place_order(buyer, event))
    if overdue:
        await let_hold_expire(sql, order)
    await send_callback(buyer.client, order)
    before = await snapshot(sql)
    for _ in range(2):
        response = await send_callback(buyer.client, order, repeated)
        assert (response.status_code, response.json()) == (200, {})
    assert await snapshot(sql) == before


@pytest.mark.parametrize(("first", "second"), [("failed", "succeeded"), ("succeeded", "failed")])
async def test_contradicting_result_is_reported(api, gateway, buyer, event, sql, first, second):
    """同一筆付款不應有兩種結果。維持先收到的結果，但可能已向使用者收款，因此必須留下紀錄。"""
    order = await start_payment(buyer, await place_order(buyer, event))
    for result in (first, first, second):
        assert (await send_callback(buyer.client, order, result)).status_code == 200
    assert (await current(buyer, order))["payment"]["status"] == first
    await api.runtime.logs.flush()
    rows = await sql.fetch(
        "SELECT level, payload FROM service_logs WHERE event = 'payment_result_conflict'"
    )
    assert [(row["level"], json.loads(row["payload"])) for row in rows] == [
        (
            "error",
            {"payment_id": order["payment"]["id"], "payment_status": first, "received": second},
        )
    ]


async def test_payment_of_a_disabled_user_still_counts(api, gateway, buyer, event, sql):
    """A7：付款結果不依賴使用者的憑證。"""
    order = await start_payment(buyer, await place_order(buyer, event))
    async with api.runtime.db.transaction() as connection:
        await set_active(connection, buyer.user.id, False)
    assert (await send_callback(api.client, order)).status_code == 200
    assert await sql.fetchval("SELECT status FROM orders") == "paid"


# 拒絕不合法的回呼


async def test_unsigned_callbacks_are_rejected(api, gateway, buyer, event, sql):
    order = await start_payment(buyer, await place_order(buyer, event))
    before = await snapshot(sql)
    content = {
        "payment_id": order["payment"]["id"],
        "status": "succeeded",
        "amount": order["total"],
        "request_id": "r",
    }
    body = json.dumps(content).encode()
    for headers in (
        {},
        {"X-Payment-Signature": "sha256=" + "0" * 64},
        signed(body, "another-secret"),
        # 簽章屬於另一份內容
        signed(body.replace(b"succeeded", b"failed")),
    ):
        response = await api.client.post("/payments/callback", content=body, headers=headers)
        assert (response.status_code, error_code(response)) == (401, "invalid_signature")
    assert await snapshot(sql) == before
    assert (
        await api.client.post("/payments/callback", content=body, headers=signed(body))
    ).is_success


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"payment_id": "1"}, "payment_id"),
        ({"payment_id": 0}, "payment_id"),
        ({"status": "refunded"}, "status"),
        ({"amount": None}, "amount"),
        ({"amount": 1.5}, "amount"),
        ({"request_id": ""}, "request_id"),
        ({"request_id": "a\x00"}, "request_id"),
        ({"extra": 1}, "extra"),
    ],
)
async def test_invalid_callback_content(api, change, field):
    order = {"payment": {"id": 1}, "total": 1}
    response = await send_callback(api.client, order, **change)
    assert (response.status_code, error_code(response)) == (422, "validation_failed")
    assert [item["field"] for item in response.json()["error"]["details"]["fields"]] == [field]


async def test_unknown_payment(api):
    response = await send_callback(api.client, {"payment": {"id": 999_999}, "total": 1})
    assert (response.status_code, error_code(response)) == (404, "not_found")


async def test_amount_must_match(api, gateway, buyer, event, sql):
    order = await start_payment(buyer, await place_order(buyer, event))
    before = await snapshot(sql)
    response = await send_callback(api.client, order, amount=order["total"] - 1)
    assert (response.status_code, error_code(response)) == (422, "payment_amount_mismatch")
    assert await snapshot(sql) == before
    await api.runtime.logs.flush()
    row = await sql.fetchrow("SELECT * FROM service_logs WHERE event = 'payment_amount_mismatch'")
    assert row["level"] == "error"
    assert json.loads(row["payload"]) == {
        "payment_id": order["payment"]["id"],
        "expected": order["total"],
        "received": order["total"] - 1,
    }
    # 之後收到正確的結果仍可處理
    assert (await send_callback(api.client, order)).status_code == 200


# 日誌


async def test_callback_is_linked_to_the_payment_request(api, gateway, buyer, event, sql):
    """M13：以付款請求的編號可查到回呼的日誌。重複的回呼不重複記錄結果。"""
    response = await request_payment(buyer, await place_order(buyer, event))
    order, request_id = response.json(), response.headers["X-Request-ID"]
    for _ in range(2):
        await send_callback(api.client, order, request_id=request_id)
    await api.runtime.logs.flush()
    rows = await sql.fetch(
        "SELECT event, payload FROM service_logs WHERE parent_request_id = $1 ORDER BY id",
        request_id,
    )
    assert [row["event"] for row in rows] == ["payment_succeeded", "http_request", "http_request"]
    assert json.loads(rows[0]["payload"]) == {
        "payment_id": order["payment"]["id"],
        "order_id": order["id"],
        "order_status": "paid",
    }
    started = await sql.fetchval(
        "SELECT payload FROM service_logs WHERE request_id = $1 AND event = 'payment_started'",
        request_id,
    )
    assert json.loads(started) == {
        "payment_id": order["payment"]["id"],
        "order_id": order["id"],
        "amount": order["total"],
    }
