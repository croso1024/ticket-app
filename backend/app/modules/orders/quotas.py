"""每人每場活動的已占用張數（B9、B10）。"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.errors import AppError, ErrorCode
from app.modules.orders.models import MAX_SEATS


async def reserve(
    connection: AsyncConnection, *, user_id: int, event_id: int, quantity: int
) -> None:
    """增加已占用張數，超過上限時失敗。

    檢查與寫入是同一個敘述：已有資料列時先鎖定，再以最新的張數判斷，因此同一人的請求會在此排隊。
    """
    parameters = {"user_id": user_id, "event_id": event_id}
    result = await connection.execute(
        text("""
            INSERT INTO purchase_quotas (user_id, event_id, seat_count)
            VALUES (:user_id, :event_id, :quantity)
            ON CONFLICT (user_id, event_id) DO UPDATE
                SET seat_count = purchase_quotas.seat_count + excluded.seat_count
                WHERE purchase_quotas.seat_count + excluded.seat_count <= :limit
            RETURNING seat_count
        """),
        parameters | {"quantity": quantity, "limit": MAX_SEATS},
    )
    if result.one_or_none() is not None:
        return
    # 不符合 WHERE 時資料列仍被鎖定，因此這裡讀到的就是判斷時的張數
    occupied = await connection.scalar(
        text("""
            SELECT seat_count FROM purchase_quotas
            WHERE user_id = :user_id AND event_id = :event_id
        """),
        parameters,
    )
    raise AppError(
        ErrorCode.PURCHASE_LIMIT_EXCEEDED,
        details={"limit": MAX_SEATS, "remaining": MAX_SEATS - occupied},
    )


async def release(
    connection: AsyncConnection, *, user_id: int, event_id: int, quantity: int
) -> None:
    await connection.execute(
        text("""
            UPDATE purchase_quotas SET seat_count = seat_count - :quantity
            WHERE user_id = :user_id AND event_id = :event_id
        """),
        {"user_id": user_id, "event_id": event_id, "quantity": quantity},
    )
