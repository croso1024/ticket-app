"""對 compose.test.yaml 啟動的整組服務訂票：Gateway、兩個 API 副本、worker 與模擬金流服務。

這組服務的資料庫不會在每次執行時清空，因此每個測試都建立新的帳號與活動，也只修改自己的資料。
"""

import asyncio
import os
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack
from typing import Any

import asyncpg
import httpx
import pytest
from sqlalchemy import text

from app.core.database import Database
from app.modules.auth.roles import Role
from app.modules.auth.service import User
from app.tools.consistency import find_inconsistencies
from app.tools.seats import generate_seats
from tests.support.accounts import PASSWORD, Account
from tests.support.database import wait_until_blocked
from tests.support.events import event_request
from tests.support.orders import (
    cancel_order,
    let_hold_expire,
    outcome,
    place_order,
    request_order,
    seat_ids,
)
from tests.support.payments import request_payment
from tests.support.waiting import wait_until_equal

GATEWAY_URL = os.environ.get("STACK_GATEWAY_URL")

pytestmark = pytest.mark.skipif(not GATEWAY_URL, reason="需要 compose.test.yaml 啟動的服務")

SignUp = Callable[[], Awaitable[Account]]


@pytest.fixture
async def stack_sql() -> AsyncIterator[asyncpg.Connection]:
    connection = await asyncpg.connect(os.environ["STACK_DATABASE_URL"])
    yield connection
    await connection.close()


@pytest.fixture(autouse=True)
async def stack_db() -> AsyncIterator[Database]:
    """測試結束後，整個資料庫必須互相一致。"""
    db = Database(os.environ["STACK_DATABASE_URL"], application_name="tests", pool_size=1)
    try:
        yield db
        async with db.autocommit() as connection:
            assert await find_inconsistencies(connection) == {}
    finally:
        await db.close()


@pytest.fixture
async def sign_up() -> AsyncIterator[SignUp]:
    """註冊新帳號並登入，每個帳號使用各自的連線與 cookie。"""
    async with AsyncExitStack() as clients:

        async def create_account() -> Account:
            client = await clients.enter_async_context(
                httpx.AsyncClient(base_url=f"{GATEWAY_URL}/api/v1", trust_env=False, timeout=15)
            )
            credentials = {"email": f"{uuid.uuid4().hex}@example.com", "password": PASSWORD}
            registered = await client.post("/auth/register", json=credentials)
            assert registered.status_code == 201, registered.text
            logged_in = await client.post("/auth/login", json=credentials)
            assert logged_in.status_code == 200, logged_in.text
            user = logged_in.json()
            return Account(User(user["id"], user["email"], Role(user["role"])), client)

        yield create_account


async def open_sale(db: Database, owner: Account, *, seats: int) -> dict[str, Any]:
    """建立並發布開賣中的活動，A 區有一排 `seats` 個座位。"""
    created = await owner.client.post("/events", json=event_request())
    assert created.status_code == 201, created.text
    event = created.json()
    async with db.transaction() as connection:
        await generate_seats(
            connection, event_id=event["id"], zone_code="A", rows=1, seats_per_row=seats
        )
    published = await owner.client.post(
        f"/events/{event['id']}/publish", json={"version": event["version"]}
    )
    assert published.status_code == 200, published.text
    return published.json()


async def seat_statuses(sql: asyncpg.Connection, event: dict[str, Any]) -> list[str]:
    rows = await sql.fetch("SELECT status FROM seats WHERE event_id = $1", event["id"])
    return [row["status"] for row in rows]


async def wait_for_payment(sql: asyncpg.Connection, payment_id: int, *statuses: str) -> str:
    """等到付款成為其中一種狀態，回傳該狀態。

    上限短於主動查詢的 10 秒，因此等到的付款結果只可能來自回呼。退款則由 worker 每秒檢查。
    """

    async def read() -> str:
        return await sql.fetchval("SELECT status FROM payments WHERE id = $1", payment_id)

    async def is_done() -> bool:
        return await read() in statuses

    await wait_until_equal(is_done, True, limit_seconds=8)
    return await read()


async def pay_until_succeeded(
    sql: asyncpg.Connection, buyer: Account, order: dict[str, Any]
) -> tuple[dict[str, Any], str]:
    """回傳付款後的訂單，以及成功的付款請求的編號。

    結果由付款編號決定，測試無法指定，因此失敗時再付一次（B5）。
    """
    for _ in range(10):
        response = await request_payment(buyer, order)
        assert response.status_code == 202, response.text
        payment_id = response.json()["payment"]["id"]
        status = await wait_for_payment(sql, payment_id, "succeeded", "failed")
        current = (await buyer.client.get(f"/orders/{order['id']}")).json()
        assert current["payment"] == {"id": payment_id, "status": status}
        if status == "succeeded":
            return current, response.headers["X-Request-ID"]
        assert current["status"] == "pending_payment"
    raise AssertionError("連續付款失敗 10 次")


async def wait_for_logs(
    sql: asyncpg.Connection,
    request_id: str,
    expected: set[tuple[str, str]],
    *,
    column: str = "request_id",
) -> None:
    """等到所有的（服務, 事件）都能以此編號查到。日誌為批次寫入，會晚約 1 秒。"""

    async def missing() -> set[tuple[str, str]]:
        rows = await sql.fetch(
            f"SELECT service, event FROM service_logs WHERE {column} = $1", request_id
        )
        return expected - {(row["service"], row["event"]) for row in rows}

    await wait_until_equal(missing, set(), limit_seconds=5)


async def test_payment_is_confirmed_by_the_callback(stack_sql, stack_db, sign_up):
    buyer = await sign_up()
    event = await open_sale(stack_db, buyer, seats=2)
    order = await place_order(buyer, event, quantity=2)
    assert (order["status"], await seat_statuses(stack_sql, event)) == (
        "pending_payment",
        ["held", "held"],
    )
    paid, request_id = await pay_until_succeeded(stack_sql, buyer, order)
    assert (paid["status"], await seat_statuses(stack_sql, event)) == ("paid", ["sold", "sold"])

    # M13：以付款請求的編號查到兩個服務，以及由金流服務發出、另有編號的回呼
    await wait_for_logs(
        stack_sql,
        request_id,
        {
            ("api", "http_request"),
            ("api", "payment_started"),
            ("payment", "payment_accepted"),
            ("payment", "callback_sent"),
        },
    )
    await wait_for_logs(
        stack_sql,
        request_id,
        {("api", "http_request"), ("api", "payment_succeeded")},
        column="parent_request_id",
    )


async def test_cancelled_order_is_refunded_by_the_worker(stack_sql, stack_db, sign_up):
    buyer = await sign_up()
    event = await open_sale(stack_db, buyer, seats=2)
    order = await place_order(buyer, event, quantity=2)
    paid, request_id = await pay_until_succeeded(stack_sql, buyer, order)

    response = await cancel_order(buyer, order)
    assert (response.status_code, response.json()["status"]) == (200, "cancelled")
    # 不等待退款即釋放座位（B20）
    assert await seat_statuses(stack_sql, event) == ["available", "available"]

    await wait_for_payment(stack_sql, paid["payment"]["id"], "refunded")
    current = (await buyer.client.get(f"/orders/{order['id']}")).json()
    assert (current["status"], current["payment"]["status"]) == ("cancelled", "refunded")
    await wait_for_logs(
        stack_sql, request_id, {("payment", "refund_completed"), ("worker", "payment_refunded")}
    )


async def test_overdue_order_is_released_by_the_worker(stack_sql, stack_db, sign_up):
    buyer = await sign_up()
    event = await open_sale(stack_db, buyer, seats=2)
    response = await request_order(buyer, event, quantity=2)
    order = response.json()
    await let_hold_expire(stack_sql, order)

    async def status() -> str:
        # API 在處理之前就會顯示為逾時（B25），因此直接讀取資料庫
        return await stack_sql.fetchval("SELECT status FROM orders WHERE id = $1", order["id"])

    await wait_until_equal(status, "expired", limit_seconds=5)
    assert await seat_statuses(stack_sql, event) == ["available", "available"]
    await wait_for_logs(stack_sql, response.headers["X-Request-ID"], {("worker", "order_expired")})


async def test_only_one_of_many_buyers_gets_the_seat(stack_sql, stack_db, sign_up):
    buyers = await asyncio.gather(*(sign_up() for _ in range(20)))
    event = await open_sale(stack_db, buyers[0], seats=1)
    [seat] = await seat_ids(stack_sql, event)
    # 先鎖定活動，讓所有請求停在檢查售票期間。確認全部到達後才放行，否則可能是依序執行。
    # 以另一條連線觀察：transaction 內看不到之後才建立的連線
    async with stack_db.transaction() as connection:
        await connection.execute(
            text("SELECT id FROM events WHERE id = :id FOR UPDATE"), {"id": event["id"]}
        )
        ordering = [
            asyncio.create_task(request_order(buyer, event, seats=[seat])) for buyer in buyers
        ]
        await wait_until_blocked(stack_sql, len(buyers))
    responses = await asyncio.gather(*ordering)

    assert Counter(map(outcome, responses)) == {"201": 1, "seats_unavailable": 19}
    [order_id] = [response.json()["id"] for response in responses if response.is_success]
    row = await stack_sql.fetchrow("SELECT status, order_id FROM seats WHERE id = $1", seat)
    assert tuple(row) == ("held", order_id)

    request_ids = [response.headers["X-Request-ID"] for response in responses]

    async def requests_by_replica() -> list[int]:
        rows = await stack_sql.fetch(
            "SELECT count(*) FROM service_logs WHERE request_id = ANY($1)"
            " AND event = 'http_request' GROUP BY instance_id ORDER BY 1",
            request_ids,
        )
        return [row["count"] for row in rows]

    async def logged_requests() -> int:
        return sum(await requests_by_replica())

    await wait_until_equal(logged_requests, len(buyers), limit_seconds=5)
    assert len(await requests_by_replica()) == 2
