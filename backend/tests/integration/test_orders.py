"""下單與查詢訂單（B9～B18、B24、B25、B29～B31）。"""

import json
from datetime import datetime, timedelta

import pytest
import time_machine
from sqlalchemy import text

from app.modules.auth.roles import Role
from app.modules.orders import seats as seat_store
from app.modules.orders.models import service_fee
from app.tools.seats import generate_seats
from tests.support.accounts import log_in, sign_in
from tests.support.api import error_code, make_settings, running_api
from tests.support.events import create_draft, create_published
from tests.support.orders import (
    let_hold_expire,
    order_request,
    outcome,
    place_order,
    request_order,
    seat_ids,
)

pytestmark = pytest.mark.usefixtures("consistent_data")


def fields(response) -> list[str]:
    assert (response.status_code, error_code(response)) == (422, "validation_failed")
    return [problem["field"] for problem in response.json()["error"]["details"]["fields"]]


def details(response) -> dict:
    return response.json()["error"]["details"]


# 建立


async def test_order_for_specified_seats(api, sql):
    buyer = await sign_in(api)
    event = await create_published(api, await sign_in(api))
    seats = await seat_ids(sql, event)
    response = await request_order(buyer, event, seats=[seats[2], seats[0]])
    assert response.status_code == 201
    assert "Idempotency-Replayed" not in response.headers
    order = response.json()
    for name in ("created_at", "hold_expires_at", "server_time"):
        order[name] = datetime.fromisoformat(order[name])
    assert order["hold_expires_at"] - order["created_at"] == timedelta(minutes=5)
    assert timedelta() <= order["server_time"] - order["created_at"] < timedelta(seconds=5)
    for name in ("created_at", "hold_expires_at", "server_time"):
        del order[name]
    assert order == {
        "id": order["id"],
        "event": {
            "id": event["id"],
            "title": event["title"],
            "sale_ends_at": event["sale_ends_at"],
        },
        "user": {"id": buyer.user.id, "email": buyer.user.email},
        "status": "pending_payment",
        "items": [
            {
                "seat_id": seat_id,
                "zone_code": "A",
                "row_label": "1",
                "seat_number": number,
                "price": 4800,
            }
            for seat_id, number in ((seats[0], 1), (seats[2], 3))
        ],
        "subtotal": 9600,
        "service_fee": 480,
        "total": 10080,
        "payment": None,
    }
    again = await buyer.client.get(f"/orders/{order['id']}")
    assert again.status_code == 200
    assert {key: again.json()[key] for key in order} == order
    rows = await sql.fetch("SELECT status, order_id, version FROM seats ORDER BY id")
    held = ("held", order["id"], 2)
    assert [tuple(row) for row in rows] == [held, ("available", None, 1)] * 2


async def test_order_for_a_zone(api, sql):
    buyer = await sign_in(api)
    event = await create_draft(api, buyer, seats=1)
    async with api.runtime.db.transaction() as connection:
        await generate_seats(
            connection, event_id=event["id"], zone_code="B", rows=1, seats_per_row=5
        )
    await buyer.client.post(f"/events/{event['id']}/publish", json={"version": 1})
    order = await place_order(buyer, event, zone="B", quantity=3)
    assert [item["zone_code"] for item in order["items"]] == ["B"] * 3
    assert [item["seat_number"] for item in order["items"]] == [1, 2, 3]
    assert (order["subtotal"], order["service_fee"], order["total"]) == (10800, 540, 11340)


@pytest.mark.parametrize(
    ("subtotal", "fee"),
    # 5% 剛好是 0.5 元時進位
    [(0, 0), (9, 0), (10, 1), (29, 1), (30, 2), (9600, 480), (9610, 481), (40_000_000, 2_000_000)],
)
def test_service_fee_is_rounded_half_up(subtotal, fee):
    assert service_fee(subtotal) == fee


async def test_free_seats_can_be_ordered(api):
    buyer = await sign_in(api)
    event = await create_published(api, buyer, zones=[{"zone_code": "A", "price": 0}])
    assert (await place_order(buyer, event))["total"] == 0


async def test_hold_duration_is_configurable(database_url):
    async with running_api(make_settings(database_url, order_hold_seconds=10)) as api:
        buyer = await sign_in(api)
        order = await place_order(buyer, await create_published(api, buyer))
    held_for = datetime.fromisoformat(order["hold_expires_at"]) - datetime.fromisoformat(
        order["created_at"]
    )
    assert held_for == timedelta(seconds=10)


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"seat_ids": []}, "seat_ids"),
        ({"seat_ids": [1, 2, 3, 4, 5]}, "seat_ids"),
        ({"seat_ids": [1, 1]}, "seat_ids"),
        ({"seat_ids": ["1"]}, "seat_ids.0"),
        ({"seat_ids": [0]}, "seat_ids.0"),
        ({"seat_ids": [2**63]}, "seat_ids.0"),
        ({"seat_ids": [1], "zone_code": "A", "quantity": 1}, "body"),
        ({"seat_ids": [1], "quantity": 1}, "body"),
        ({}, "body"),
        ({"zone_code": "A"}, "body"),
        ({"quantity": 1}, "body"),
        ({"zone_code": "A", "quantity": 0}, "quantity"),
        ({"zone_code": "A", "quantity": 5}, "quantity"),
        ({"zone_code": "A", "quantity": 1.5}, "quantity"),
        ({"zone_code": "a" * 21, "quantity": 1}, "zone_code"),
        ({"seat_ids": [1], "event_id": 0}, "event_id"),
        ({"seat_ids": [1], "user_id": 1}, "user_id"),
    ],
)
async def test_invalid_content(api, change, field):
    buyer = await sign_in(api)
    response = await buyer.client.post(
        "/orders", json={"event_id": 1} | change, headers={"Idempotency-Key": "k"}
    )
    assert fields(response) == [field]


async def test_seats_and_zones_must_belong_to_the_event(api, sql):
    """不可回覆 seats_unavailable，否則會計入購票失敗率（M7）。"""
    buyer = await sign_in(api)
    event, another = await create_published(api, buyer), await create_published(api, buyer)
    [own, *_], [foreign, *_] = await seat_ids(sql, event), await seat_ids(sql, another)
    for seats in ([foreign], [own, foreign], [own, 999_999]):
        assert fields(await request_order(buyer, event, seats=seats)) == ["seat_ids"]
    assert fields(await request_order(buyer, event, zone="Z")) == ["zone_code"]
    assert await sql.fetchval("SELECT count(*) FROM orders") == 0


@pytest.mark.parametrize("key", ["", " ", "a b", "a" * 65, "é"])
async def test_invalid_idempotency_key(api, key):
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    response = await buyer.client.post(
        "/orders", json=order_request(event), headers=[(b"Idempotency-Key", key.encode("latin-1"))]
    )
    assert fields(response) == ["Idempotency-Key"]


async def test_idempotency_key_is_required(api):
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    response = await buyer.client.post("/orders", json=order_request(event))
    assert (response.status_code, error_code(response)) == (400, "idempotency_key_required")


# 售票期間與可見性


@pytest.mark.parametrize("hours", [-1, 0, 1])
@pytest.mark.parametrize(
    ("starts", "ends", "reason"),
    [
        ("1 minute", "2 minutes", "not_started"),
        ("-2 minutes", "-1 second", "ended"),
        # 尚未開賣就提前結束售票（E3）
        ("1 minute", "-1 minute", "ended"),
        ("-1 second", "1 minute", None),
    ],
)
async def test_sale_period_uses_the_database_clock(api, sql, starts, ends, reason, hours):
    """應用程式的時鐘偏移一小時，結果必須不變。"""
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    now = await sql.fetchval("SELECT now()")
    with time_machine.travel(now + timedelta(hours=hours), tick=True):
        await sql.execute(
            "UPDATE events SET sale_starts_at = now() + $1::text::interval,"
            " sale_ends_at = now() + $2::text::interval",
            starts,
            ends,
        )
        response = await request_order(buyer, event)
    if reason is None:
        assert response.status_code == 201
    else:
        assert outcome(response) == "sale_not_open"
        assert details(response) == {"reason": reason}


async def test_draft_is_only_visible_to_its_creator(api):
    owner, other = await sign_in(api), await sign_in(api)
    draft = await create_draft(api, owner, seats=1)
    assert outcome(await request_order(other, draft)) == "not_found"
    assert outcome(await request_order(other, {"id": 999_999})) == "not_found"
    response = await request_order(owner, draft)
    assert (outcome(response), details(response)) == ("sale_not_open", {"reason": "not_published"})


async def test_conditions_are_checked_in_the_documented_order(api, sql):
    """同時不符合多項時，依 docs/API.md「建立訂單」的順序回覆第一項。"""
    buyer, rival = await sign_in(api), await sign_in(api)
    event = await create_published(api, buyer, seats=8)
    seats = await seat_ids(sql, event)
    await place_order(buyer, event, seats=seats[:4], key="used")
    await place_order(rival, event, seats=seats[4:])
    await sql.execute("UPDATE events SET sale_ends_at = now()")
    assert outcome(await request_order(buyer, event, seats=[999_999], key="used")) == (
        "idempotency_key_reused"
    )
    assert outcome(await request_order(buyer, event, seats=[999_999])) == "sale_not_open"
    await sql.execute("UPDATE events SET sale_ends_at = now() + interval '1 hour'")
    assert outcome(await request_order(buyer, event, seats=[999_999])) == "validation_failed"
    assert outcome(await request_order(buyer, event, seats=seats[4:])) == "purchase_limit_exceeded"


# 座位與限購


async def test_unavailable_seats_fail_as_a_whole(api, sql):
    """B11：只要有一個座位無法取得，就不鎖定任何座位，也不占用額度。"""
    buyer, rival = await sign_in(api), await sign_in(api)
    event = await create_published(api, buyer, seats=4)
    seats = await seat_ids(sql, event)
    await place_order(rival, event, seats=seats[1:3])
    response = await request_order(buyer, event, seats=seats)
    assert (response.status_code, outcome(response)) == (409, "seats_unavailable")
    assert details(response) == {"seat_ids": seats[1:3]}
    assert await sql.fetchval("SELECT count(*) FROM seats WHERE status = 'available'") == 2
    assert await sql.fetchval("SELECT count(*) FROM purchase_quotas WHERE seat_count > 0") == 1

    # 系統配位時不提供座位編號
    response = await request_order(buyer, event, quantity=3)
    assert (outcome(response), details(response)) == ("seats_unavailable", {})
    # 剩餘的座位仍可購買
    assert len((await place_order(buyer, event, quantity=2))["items"]) == 2


async def test_purchase_limit_counts_all_orders_of_the_event(api, sql):
    buyer = await sign_in(api)
    event, another = (
        await create_published(api, buyer, seats=8),
        await create_published(api, buyer),
    )
    await place_order(buyer, event, quantity=3)
    response = await request_order(buyer, event, quantity=2)
    assert (response.status_code, outcome(response)) == (409, "purchase_limit_exceeded")
    assert details(response) == {"limit": 4, "remaining": 1}
    await place_order(buyer, event, quantity=1)
    assert details(await request_order(buyer, event)) == {"limit": 4, "remaining": 0}
    # 其他活動與其他使用者不受影響
    await place_order(buyer, another, quantity=4)
    await place_order(await sign_in(api), event, quantity=4)


async def test_admin_has_the_same_limit(api):
    admin = await sign_in(api, Role.ADMIN)
    event = await create_published(api, admin, seats=8)
    await place_order(admin, event, quantity=4)
    assert outcome(await request_order(admin, event)) == "purchase_limit_exceeded"


async def test_allocation_reads_only_available_seats(api, sql):
    """售完後不可讀過整區的座位，否則持續湧入的請求會拖垮資料庫。"""
    event = await create_draft(api, await sign_in(api))
    async with api.runtime.db.transaction() as connection:
        await generate_seats(
            connection, event_id=event["id"], zone_code="A", rows=100, seats_per_row=50
        )
    await sql.execute("ALTER TABLE seats DROP CONSTRAINT seats_order_id_fkey")
    try:
        await sql.execute("UPDATE seats SET status = 'sold', order_id = 1")
        await sql.execute("VACUUM ANALYZE seats")
        zone_id = await sql.fetchval("SELECT min(zone_id) FROM seats")
        async with api.runtime.db.transaction() as connection:
            result = await connection.execute(
                text(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {seat_store.PICK_IN_ZONE}"),
                {"zone_id": zone_id, "quantity": 2},
            )
            [plan] = result.scalar_one()
        assert "seats_available_idx" in json.dumps(plan)
        assert plan["Plan"]["Shared Hit Blocks"] + plan["Plan"]["Shared Read Blocks"] < 10
    finally:
        await sql.execute("UPDATE seats SET status = 'available', order_id = NULL")
        await sql.execute(
            "ALTER TABLE seats ADD CONSTRAINT seats_order_id_fkey"
            " FOREIGN KEY (order_id) REFERENCES orders (id)"
        )


# 逾時（B23、B25）


@pytest.mark.parametrize("hours", [-1, 0, 1])
async def test_overdue_order_is_shown_as_expired_and_frees_the_quota(api, sql, hours):
    """背景工作尚未處理時也一樣。應用程式的時鐘偏移一小時，結果必須不變。"""
    buyer = await sign_in(api)
    event = await create_published(api, buyer, seats=8)
    now = await sql.fetchval("SELECT now()")
    with time_machine.travel(now + timedelta(hours=hours), tick=True):
        overdue = await place_order(buyer, event, quantity=3)
        current = await place_order(buyer, event, quantity=1)
        await let_hold_expire(sql, overdue)

        async def listed(status: str) -> list[int]:
            response = await buyer.client.get("/orders", params={"status": status})
            return [order["id"] for order in response.json()["items"]]

        assert (await buyer.client.get(f"/orders/{overdue['id']}")).json()["status"] == "expired"
        assert await listed("expired") == [overdue["id"]]
        assert await listed("pending_payment") == [current["id"]]
        # 查詢不會改變資料
        assert await sql.fetchval("SELECT count(*) FROM orders WHERE status = 'expired'") == 0

        assert len((await place_order(buyer, event, quantity=3))["items"]) == 3
        assert outcome(await request_order(buyer, event)) == "purchase_limit_exceeded"
    rows = await sql.fetch("SELECT status FROM orders ORDER BY id")
    assert [row["status"] for row in rows] == ["expired", "pending_payment", "pending_payment"]


async def test_overdue_orders_are_released_even_if_the_new_order_fails(api, sql):
    """B17 只撤銷限購與座位，清理逾時訂單的結果仍然提交。"""
    buyer, rival = await sign_in(api), await sign_in(api)
    event = await create_published(api, buyer, seats=4)
    seats = await seat_ids(sql, event)
    overdue = await place_order(buyer, event, seats=seats[:2])
    await place_order(rival, event, seats=seats[2:])
    await let_hold_expire(sql, overdue)
    assert outcome(await request_order(buyer, event, seats=seats[2:])) == "seats_unavailable"
    assert await sql.fetchval("SELECT status FROM orders WHERE id = $1", overdue["id"]) == "expired"
    assert len((await place_order(rival, event, seats=seats[:2]))["items"]) == 2


async def test_other_users_and_events_are_not_cleaned_up(api, sql):
    buyer, other = await sign_in(api), await sign_in(api)
    event, another = await create_published(api, buyer), await create_published(api, buyer)
    for account, target in ((other, event), (buyer, another)):
        await let_hold_expire(sql, await place_order(account, target))
    await place_order(buyer, event)
    assert await sql.fetchval("SELECT count(*) FROM orders WHERE status = 'expired'") == 0


# 冪等


async def test_replaying_a_successful_order(api, sql):
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    first = await request_order(buyer, event, quantity=2, key="k")
    # 訂單之後改變狀態，仍回傳當時的內容，但時間為目前時間
    await let_hold_expire(sql, first.json())
    second = await request_order(buyer, event, quantity=2, key="k")
    assert (first.status_code, second.status_code) == (201, 201)
    assert second.headers["Idempotency-Replayed"] == "true"
    first, second = first.json(), second.json()
    assert datetime.fromisoformat(second.pop("server_time")) > datetime.fromisoformat(
        first.pop("server_time")
    )
    assert first == second
    assert await sql.fetchval("SELECT count(*) FROM orders") == 1


async def test_seat_order_does_not_change_the_content(api, sql):
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    seats = (await seat_ids(sql, event))[:2]
    first = await place_order(buyer, event, seats=seats, key="k")
    second = await place_order(buyer, event, seats=seats[::-1], key="k")
    assert first["id"] == second["id"]


async def test_key_cannot_be_reused_for_different_content(api, sql):
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    seats = await seat_ids(sql, event)
    await place_order(buyer, event, seats=seats[:1], key="k")
    for selection in ({"seats": seats[1:2]}, {"seats": seats[:2]}, {"quantity": 1}):
        response = await request_order(buyer, event, key="k", **selection)
        assert (response.status_code, outcome(response)) == (422, "idempotency_key_reused")
    assert await sql.fetchval("SELECT count(*) FROM orders") == 1


async def test_keys_belong_to_each_user(api, sql):
    event = await create_published(api, await sign_in(api))
    orders = [await place_order(await sign_in(api), event, key="same") for _ in range(2)]
    assert orders[0]["id"] != orders[1]["id"]


@pytest.mark.parametrize(
    "failure", ["sale_not_open", "purchase_limit_exceeded", "seats_unavailable"]
)
async def test_business_failures_are_replayed(api, sql, failure):
    """B17：原因消失後，相同的 key 仍得到相同的失敗結果，新的 key 才會成功。"""
    buyer, rival = await sign_in(api), await sign_in(api)
    event = await create_published(api, buyer, seats=4)
    seats = await seat_ids(sql, event)
    match failure:
        case "sale_not_open":
            await sql.execute("UPDATE events SET sale_starts_at = now() + interval '1 minute'")
        case "purchase_limit_exceeded":
            blocker = await place_order(buyer, event, seats=seats[1:])
            await sql.execute(
                "INSERT INTO seats (event_id, zone_id, row_label, seat_number)"
                " SELECT event_id, zone_id, '2', 1 FROM seats LIMIT 1"
            )
            seats = await seat_ids(sql, event)
        case "seats_unavailable":
            blocker = await place_order(rival, event, seats=seats[:1])
    target = [seats[0], seats[-1]]
    first = await request_order(buyer, event, seats=target, key="k")
    assert outcome(first) == failure
    assert "Idempotency-Replayed" not in first.headers

    await sql.execute("UPDATE events SET sale_starts_at = now() - interval '1 minute'")
    if failure != "sale_not_open":
        await let_hold_expire(sql, blocker)
        owner = buyer if failure == "purchase_limit_exceeded" else rival
        await sql.execute(
            "INSERT INTO seats (event_id, zone_id, row_label, seat_number)"
            " SELECT event_id, zone_id, '3', 1 FROM seats LIMIT 1"
        )
        # 同一位使用者再次下單時清理逾時的訂單
        await place_order(owner, event, seats=(await seat_ids(sql, event))[-1:])

    second = await request_order(buyer, event, seats=target, key="k")
    assert second.headers["Idempotency-Replayed"] == "true"
    assert second.status_code == first.status_code
    first_error, second_error = first.json()["error"], second.json()["error"]
    # 錯誤回應一律使用這一次請求的編號
    assert second_error.pop("request_id") == second.headers["X-Request-ID"]
    assert first_error.pop("request_id") != second.headers["X-Request-ID"]
    assert first_error == second_error
    assert outcome(await request_order(buyer, event, seats=target)) == "201"


async def test_other_failures_are_not_saved(api, sql, monkeypatch):
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    for problem in ({"zone": "Z"}, {"seats": [999_999]}):
        response = await request_order(buyer, event, key="k", **problem)
        assert outcome(response) == "validation_failed"

    async def fail(*_, **__):
        raise RuntimeError("模擬系統錯誤")

    with monkeypatch.context() as patch:
        patch.setattr(seat_store, "hold", fail)
        assert outcome(await request_order(buyer, event, key="k")) == "internal_error"
    # 已鎖定的座位與額度必須全部撤銷
    assert await sql.fetchval("SELECT count(*) FROM purchase_quotas") == 0
    response = await request_order(buyer, event, key="k")
    assert response.status_code == 201
    assert "Idempotency-Replayed" not in response.headers


# 查詢


async def test_only_the_buyer_and_admin_can_see_an_order(api, sql):
    buyer, other, admin = await sign_in(api), await sign_in(api), await sign_in(api, Role.ADMIN)
    event = await create_published(api, other)
    order = await place_order(buyer, event)
    path = f"/orders/{order['id']}"
    assert [(await a.client.get(path)).status_code for a in (buyer, admin, other)] == [
        200,
        200,
        404,
    ]
    # 列表只有自己的訂單，Admin 也一樣（R4）
    for account, expected in ((buyer, [order["id"]]), (admin, []), (other, [])):
        response = await account.client.get("/orders")
        assert [item["id"] for item in response.json()["items"]] == expected
    # 改為 Viewer 後不能再查詢
    await sql.execute("UPDATE users SET role = 'viewer' WHERE id = $1", buyer.user.id)
    assert (await (await log_in(api, buyer.user)).get(path)).status_code == 403


async def test_admin_can_list_all_orders(api):
    admin, first, second = await sign_in(api, Role.ADMIN), await sign_in(api), await sign_in(api)
    event, another = await create_published(api, admin), await create_published(api, admin)
    orders = [
        (await place_order(account, target))["id"]
        for account, target in ((first, event), (second, event), (first, another))
    ]

    async def listed(**params) -> list[int]:
        response = await admin.client.get("/admin/orders", params=params)
        assert response.status_code == 200, response.text
        return [item["id"] for item in response.json()["items"]]

    assert await listed() == orders[::-1]
    assert await listed(user_id=first.user.id) == [orders[2], orders[0]]
    assert await listed(event_id=event["id"]) == [orders[1], orders[0]]
    assert await listed(user_id=first.user.id, event_id=event["id"]) == [orders[0]]
    assert await listed(user_id=999_999) == []


async def test_list_filters_and_format(api, sql):
    buyer = await sign_in(api)
    event, another = await create_published(api, buyer), await create_published(api, buyer)
    first, second = await place_order(buyer, event), await place_order(buyer, another)
    content = (await buyer.client.get("/orders", params={"event_id": event["id"]})).json()
    assert content.keys() == {"items", "next_cursor", "server_time"}
    assert content["next_cursor"] is None
    [item] = content["items"]
    del first["server_time"]
    assert item == first
    # status 可重複指定
    query = "/orders?status=pending_payment&status=payment_processing&status=paid"
    listed = (await buyer.client.get(query)).json()["items"]
    assert [order["id"] for order in listed] == [second["id"], first["id"]]
    assert (await buyer.client.get("/orders?status=paid")).json()["items"] == []


async def test_pages_have_no_duplicates_while_orders_are_added(api, sql):
    buyer = await sign_in(api)
    event = await create_published(api, buyer, seats=8)
    another = await create_published(api, buyer, seats=8)
    orders = [(await place_order(buyer, e))["id"] for e in (event, another) for _ in range(2)]
    seen, cursor = [], None
    while True:
        params = {"limit": 1} | ({"cursor": cursor} if cursor else {})
        page = (await buyer.client.get("/orders", params=params)).json()
        seen += [order["id"] for order in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
        if len(seen) < 3:
            await place_order(buyer, event)
    assert seen == orders[::-1]


async def test_invalid_list_parameters(api):
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    for _ in range(2):
        await place_order(buyer, event)
    cursor = (await buyer.client.get("/orders?limit=1")).json()["next_cursor"]
    for query, field in [
        ("limit=0", "limit"),
        ("limit=101", "limit"),
        ("status=unknown", "status.0"),
        ("event_id=0", "event_id"),
        ("cursor=!!", "cursor"),
        ("cursor=é", "cursor"),
        ("cursor=bnVsbA", "cursor"),
        ("cursor=W1sieCJdLCJ5Il0", "cursor"),
        # 換頁時改變篩選條件
        (f"cursor={cursor}&status=paid", "cursor"),
        (f"cursor={cursor}&event_id={event['id']}", "cursor"),
    ]:
        assert fields(await buyer.client.get(f"/orders?{query}")) == [field], query
    # 每頁筆數不屬於篩選條件
    assert (await buyer.client.get(f"/orders?limit=50&cursor={cursor}")).status_code == 200


# 日誌


async def test_only_new_orders_are_logged(api, sql):
    """重送的請求沒有建立訂單，也不計入購票失敗率（M7）。"""
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    for _ in range(2):
        await request_order(buyer, event, quantity=3, key="ok")
        await request_order(buyer, event, quantity=2, key="failed")
    await api.runtime.logs.flush()
    rows = await sql.fetch(
        "SELECT event, payload FROM service_logs WHERE event LIKE 'order%' ORDER BY id"
    )
    order_id = await sql.fetchval("SELECT id FROM orders")
    assert [(row["event"], json.loads(row["payload"])) for row in rows] == [
        ("order_created", {"order_id": order_id, "event_id": event["id"], "seats": 3}),
        ("order_rejected", {"event_id": event["id"], "code": "purchase_limit_exceeded"}),
    ]
