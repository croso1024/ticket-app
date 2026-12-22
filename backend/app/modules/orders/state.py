"""訂單的鎖定與狀態轉換（DESIGN.md「狀態機」）。

所有操作都先鎖定訂單，再檢查狀態與期限。上鎖順序一律為「訂單 → 付款 → 限購 → 座位」。
"""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.modules.orders import quotas, seats
from app.modules.orders.models import OrderStatus

# 占用座位與額度，且期限到達後會逾時的狀態
_ACTIVE = "('pending_payment', 'payment_processing')"


class OrderStateError(Exception):
    """要求了不允許的狀態轉換。呼叫端必須先檢查並回覆對應的錯誤，發生時代表程式有錯。"""


@dataclass(frozen=True, slots=True)
class LockedOrder:
    """已鎖定的訂單。內容於取得鎖之後才讀取，直到 transaction 結束都不會被其他人改變。"""

    id: int
    event_id: int
    user_id: int
    status: OrderStatus
    total: int
    seat_count: int
    # 仍占用座位，但已過鎖位期限（B23）
    is_overdue: bool


async def lock_order(
    connection: AsyncConnection, order_id: int, *, skip_locked: bool = False
) -> LockedOrder | None:
    """鎖定訂單後讀取其內容。訂單不存在，或 `skip_locked` 且正由其他人處理時回傳 None。"""
    result = await connection.scalars(
        text(f"SELECT id FROM orders WHERE id = :id FOR UPDATE {'SKIP LOCKED' * skip_locked}"),
        {"id": order_id},
    )
    if result.one_or_none() is None:
        return None
    [order] = await _read_locked(connection, [order_id])
    return order


# 每次下單都會執行，必須由使用者的索引尋找：一個人的訂單不多，同一活動的訂單則有上萬筆。
# 開賣後統計資料尚未更新時，PostgreSQL 會誤以為其他索引更快，因此讓其他條件無法使用索引：
# - event_id + 0：不使用 orders_event_id_idx
# - 以排除的方式表示 _ACTIVE：不符合部分索引 orders_hold_expires_at_idx 的條件
LOCK_OVERDUE = """
    SELECT id FROM orders
    WHERE user_id = :user_id AND event_id + 0 = :event_id
      AND status NOT IN ('paid', 'cancelled', 'expired')
      AND hold_expires_at <= clock_timestamp()
    ORDER BY id
    FOR UPDATE
"""


async def lock_overdue_orders(
    connection: AsyncConnection, *, user_id: int, event_id: int
) -> list[LockedOrder]:
    """鎖定此使用者在此活動已過期限的訂單。依編號順序鎖定，避免與同一人的其他請求互相等待。"""
    result = await connection.scalars(
        text(LOCK_OVERDUE), {"user_id": user_id, "event_id": event_id}
    )
    order_ids = result.all()
    return await _read_locked(connection, order_ids) if order_ids else []


async def expire(connection: AsyncConnection, order: LockedOrder) -> None:
    """將已過期限的訂單轉為逾時，並釋放座位與額度。處理中的付款不受影響，之後繼續查詢（B21）。"""
    if not order.is_overdue:
        raise OrderStateError(f"訂單為 {order.status}，尚未逾時")
    await _finish(connection, order, "expired")


async def cancel(connection: AsyncConnection, order: LockedOrder) -> None:
    """取消訂單並釋放座位與額度。已付款時，退款由呼叫端在同一個 transaction 提出。"""
    if order.status not in ("pending_payment", "paid") or order.is_overdue:
        raise OrderStateError(f"訂單為 {order.status}，不可取消")
    await _finish(connection, order, "cancelled")


async def _finish(connection: AsyncConnection, order: LockedOrder, status: OrderStatus) -> None:
    await set_status(connection, order, status)
    await quotas.release(
        connection, user_id=order.user_id, event_id=order.event_id, quantity=order.seat_count
    )
    await seats.release(connection, order.id, expected=order.seat_count)


async def set_status(connection: AsyncConnection, order: LockedOrder, status: OrderStatus) -> None:
    await connection.execute(
        text("UPDATE orders SET status = :status WHERE id = :id"),
        {"id": order.id, "status": status},
    )


async def _read_locked(connection: AsyncConnection, order_ids: Sequence[int]) -> list[LockedOrder]:
    # 必須與上鎖分成兩個敘述：同一個敘述讀到的時間可能早於取得鎖的時間，會漏算排隊期間
    result = await connection.execute(
        text(f"""
            SELECT id, event_id, user_id, status, total,
                   (SELECT count(*) FROM order_items WHERE order_id = orders.id) AS seat_count,
                   status IN {_ACTIVE} AND hold_expires_at <= clock_timestamp() AS is_overdue
            FROM orders WHERE id = ANY(CAST(:ids AS bigint[]))
            ORDER BY id
        """),
        {"ids": list(order_ids)},
    )
    return [LockedOrder(**row) for row in result.mappings()]
