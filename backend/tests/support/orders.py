"""下單與檢查結果。"""

import asyncio
import uuid
from typing import Any

import asyncpg
import httpx

from tests.support.accounts import Account, sign_in
from tests.support.api import RunningApi, error_code


async def sign_in_many(count: int, *apis: RunningApi) -> list[Account]:
    """建立多個使用者並登入，平均分散到各個 API 副本。"""
    return await asyncio.gather(*(sign_in(apis[index % len(apis)]) for index in range(count)))


async def seat_ids(sql: asyncpg.Connection, event: dict[str, Any]) -> list[int]:
    rows = await sql.fetch("SELECT id FROM seats WHERE event_id = $1 ORDER BY id", event["id"])
    return [row["id"] for row in rows]


def order_request(
    event: dict[str, Any],
    *,
    seats: list[int] | None = None,
    quantity: int | None = None,
    zone: str = "A",
) -> dict[str, Any]:
    if seats is not None:
        return {"event_id": event["id"], "seat_ids": seats}
    return {"event_id": event["id"], "zone_code": zone, "quantity": quantity or 1}


async def request_order(
    account: Account, event: dict[str, Any], *, key: str | None = None, **selection: Any
) -> httpx.Response:
    """送出下單請求。沒有指定 key 時，每次使用新的 key。"""
    return await account.client.post(
        "/orders",
        json=order_request(event, **selection),
        headers={"Idempotency-Key": key or str(uuid.uuid4())},
    )


async def place_order(account: Account, event: dict[str, Any], **options: Any) -> dict[str, Any]:
    """下單並確認成功，回傳訂單。"""
    response = await request_order(account, event, **options)
    assert response.status_code == 201, response.text
    return response.json()


async def cancel_order(account: Account, order: dict[str, Any]) -> httpx.Response:
    return await account.client.post(f"/orders/{order['id']}/cancel")


async def snapshot(sql: asyncpg.Connection) -> list[list[asyncpg.Record]]:
    """所有會因付款、取消與逾時改變的資料。"""
    tables = ("orders", "payments", "seats", "seat_events", "purchase_quotas")
    return [await sql.fetch(f"SELECT * FROM {table} ORDER BY 1, 2") for table in tables]


async def let_hold_expire(sql: asyncpg.Connection, order: dict[str, Any]) -> None:
    """將鎖位期限改到過去，不等待真實時間。"""
    await sql.execute(
        "UPDATE orders SET hold_expires_at = now() - interval '1 second' WHERE id = $1",
        order["id"],
    )


def outcome(response: httpx.Response) -> str:
    """成功時為狀態碼，失敗時為錯誤的 code。"""
    return error_code(response) if response.is_error else str(response.status_code)
