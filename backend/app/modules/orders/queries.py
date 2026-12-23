"""查詢訂單。只讀取，不改變任何資料。"""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.api.pagination import decode_cursor, encode_cursor
from app.core.database import Database
from app.core.errors import AppError, ErrorCode, field_error
from app.modules.auth.roles import Role
from app.modules.auth.service import User
from app.modules.orders.models import Order, OrderContent, OrderList, OrderStatus

# 已過期限但背景工作尚未處理的訂單，一律視為逾時（B25）。`clock` 必須提供 server_time
ORDER_STATUS = """
    CASE
        WHEN orders.status IN ('pending_payment', 'payment_processing')
             AND orders.hold_expires_at <= clock.server_time THEN 'expired'
        ELSE orders.status
    END
"""

_SELECT_ORDERS = f"""
    SELECT orders.id, {ORDER_STATUS} AS status, orders.subtotal, orders.service_fee, orders.total,
           orders.hold_expires_at, orders.created_at, clock.server_time,
           json_build_object(
               'id', events.id, 'title', events.title, 'sale_ends_at', events.sale_ends_at
           ) AS event,
           json_build_object('id', users.id, 'email', users.email) AS "user",
           (
               SELECT json_agg(
                   json_build_object(
                       'seat_id', seats.id, 'zone_code', event_zones.zone_code,
                       'row_label', seats.row_label, 'seat_number', seats.seat_number,
                       'price', order_items.price
                   ) ORDER BY seats.id
               )
               FROM order_items
               JOIN seats ON seats.id = order_items.seat_id
               JOIN event_zones ON event_zones.id = seats.zone_id
               WHERE order_items.order_id = orders.id
           ) AS items,
           (
               SELECT json_build_object('id', payments.id, 'status', payments.status)
               FROM payments WHERE payments.order_id = orders.id
               ORDER BY payments.id DESC LIMIT 1
           ) AS payment
    FROM orders
    CROSS JOIN (SELECT clock_timestamp() AS server_time) AS clock
    JOIN events ON events.id = orders.event_id
    JOIN users ON users.id = orders.user_id
"""


async def load_order(connection: AsyncConnection, order_id: int) -> Order | None:
    result = await connection.execute(
        text(f"{_SELECT_ORDERS} WHERE orders.id = :id"), {"id": order_id}
    )
    row = result.mappings().one_or_none()
    return Order.model_validate(dict(row)) if row is not None else None


async def get_order(db: Database, user: User, order_id: int) -> Order:
    async with db.autocommit() as connection:
        order = await load_order(connection, order_id)
    if order is None or not can_see(user, order.user.id):
        raise AppError(ErrorCode.NOT_FOUND)
    return order


def can_see(user: User, buyer_id: int) -> bool:
    """只有本人與 Admin 可得知訂單存在。角色由端點的授權宣告檢查。"""
    return user.role is Role.ADMIN or user.id == buyer_id


async def list_orders(
    db: Database,
    *,
    user_id: int | None,
    event_id: int | None,
    statuses: Sequence[OrderStatus],
    limit: int,
    cursor: str | None,
) -> OrderList:
    """由新到舊。`user_id` 為 None 時不限使用者，只供 Admin 使用。"""
    filters = {"user_id": user_id, "event_id": event_id, "statuses": sorted(set(statuses))}
    query, parameters = build_list_query(
        user_id=user_id,
        event_id=event_id,
        statuses=filters["statuses"],
        # 多讀一筆，用來判斷是否還有下一頁
        limit=limit + 1,
        before_id=_last_id(decode_cursor(cursor, filters)) if cursor is not None else None,
    )
    async with db.autocommit() as connection:
        result = await connection.execute(text(query), parameters)
        orders = [OrderContent.model_validate(dict(row)) for row in result.mappings()]
        server_time = await connection.scalar(text("SELECT clock_timestamp()"))
    has_more = len(orders) > limit
    orders = orders[:limit]
    next_cursor = encode_cursor([orders[-1].id], filters) if has_more else None
    return OrderList(items=orders, next_cursor=next_cursor, server_time=server_time)


def build_list_query(
    *,
    user_id: int | None,
    event_id: int | None,
    statuses: Sequence[OrderStatus],
    limit: int,
    before_id: int | None,
) -> tuple[str, dict[str, Any]]:
    conditions: list[str] = []
    parameters: dict[str, Any] = {"limit": limit}
    if user_id is not None:
        conditions.append("orders.user_id = :user_id")
        parameters["user_id"] = user_id
    if event_id is not None:
        # 已指定使用者時，不可由活動的索引尋找，理由見 state.LOCK_OVERDUE
        column = "orders.event_id" if user_id is None else "orders.event_id + 0"
        conditions.append(f"{column} = :event_id")
        parameters["event_id"] = event_id
    if statuses:
        conditions.append(f"{ORDER_STATUS} = ANY(CAST(:statuses AS text[]))")
        parameters["statuses"] = list(statuses)
    if before_id is not None:
        conditions.append("orders.id < :before_id")
        parameters["before_id"] = before_id
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    return f"{_SELECT_ORDERS} {where} ORDER BY orders.id DESC LIMIT :limit", parameters


def _last_id(position: list[Any]) -> int:
    match position:
        case [int(order_id)] if 0 < order_id < 2**63:
            return order_id
    raise field_error("cursor", "不是有效的 cursor")
