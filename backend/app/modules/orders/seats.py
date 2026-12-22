"""座位的挑選與狀態變更。配位邏輯只存在於此，之後可在此加入連號等策略。

座位的每次變更都在同一個敘述中加上 version 並寫入座位事件，因此不會有變更卻沒有事件。
"""

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.errors import AppError, ErrorCode, field_error
from app.modules.orders.models import SeatSelection, ZoneSelection


class SeatStateError(Exception):
    """座位與訂單的狀態不一致。代表程式有錯，必須撤銷整個 transaction，不可只處理一部分。"""


@dataclass(frozen=True, slots=True)
class PricedSeat:
    id: int
    price: int


@dataclass(frozen=True, slots=True)
class SpecifiedSeats:
    prices: dict[int, int]


@dataclass(frozen=True, slots=True)
class SeatsInZone:
    zone_id: int
    price: int
    quantity: int


Candidates = SpecifiedSeats | SeatsInZone


FIND_SPECIFIED = """
    SELECT seats.id, seats.event_id, event_zones.price
    FROM seats JOIN event_zones ON event_zones.id = seats.zone_id
    WHERE seats.id = ANY(CAST(:seat_ids AS bigint[]))
"""


async def find_candidates(
    connection: AsyncConnection, event_id: int, selection: SeatSelection | ZoneSelection
) -> Candidates:
    """確認座位或區域屬於此活動，並取得票價。不鎖定，也不檢查是否可購買。"""
    if isinstance(selection, SeatSelection):
        result = await connection.execute(
            text(FIND_SPECIFIED), {"seat_ids": list(selection.seat_ids)}
        )
        # 不在 SQL 篩選活動：統計資料過舊時，PostgreSQL 會改為讀過該活動的所有座位
        prices = {row.id: row.price for row in result if row.event_id == event_id}
        if len(prices) != selection.quantity:
            raise field_error("seat_ids", "包含不屬於此活動的座位")
        return SpecifiedSeats(prices)

    result = await connection.execute(
        text("SELECT id, price FROM event_zones WHERE event_id = :event_id AND zone_code = :code"),
        {"event_id": event_id, "code": selection.zone_code},
    )
    zone = result.one_or_none()
    if zone is None:
        raise field_error("zone_code", "活動沒有這個區域")
    return SeatsInZone(zone.id, zone.price, selection.quantity)


# SKIP LOCKED：被其他人鎖定的座位視為無法購買，不等待。取得的座位鎖定到 transaction 結束，
# 其間沒有其他人能改變其狀態
_PICK_SPECIFIED = """
    SELECT id FROM seats
    WHERE id = ANY(CAST(:seat_ids AS bigint[])) AND status = 'available'
    ORDER BY id
    FOR UPDATE SKIP LOCKED
"""
# 條件與排序必須與部分索引 seats_available_idx 一致，售完後才不需讀過整區的座位。
# 依 id 排序時，主鍵也能提供相同的順序。開賣後統計資料尚未更新，PostgreSQL 仍以為大部分座位可購買，
# 會選用主鍵而讀過所有已售出的座位；依 id + 0 排序則只有此索引適用
PICK_IN_ZONE = """
    SELECT id FROM seats
    WHERE zone_id = :zone_id AND status = 'available'
    ORDER BY id + 0 LIMIT :quantity
    FOR UPDATE SKIP LOCKED
"""


async def pick(connection: AsyncConnection, candidates: Candidates) -> list[PricedSeat]:
    """挑選並鎖定座位。數量不足時整筆失敗（B11），已取得的鎖由呼叫端撤銷 savepoint 時釋放。"""
    if isinstance(candidates, SpecifiedSeats):
        result = await connection.scalars(
            text(_PICK_SPECIFIED), {"seat_ids": list(candidates.prices)}
        )
        picked = [PricedSeat(seat_id, candidates.prices[seat_id]) for seat_id in result]
        missing = sorted(candidates.prices.keys() - {seat.id for seat in picked})
        if missing:
            raise AppError(ErrorCode.SEATS_UNAVAILABLE, details={"seat_ids": missing})
        return picked

    result = await connection.scalars(
        text(PICK_IN_ZONE), {"zone_id": candidates.zone_id, "quantity": candidates.quantity}
    )
    picked = [PricedSeat(seat_id, candidates.price) for seat_id in result]
    if len(picked) < candidates.quantity:
        raise AppError(ErrorCode.SEATS_UNAVAILABLE)
    return picked


async def hold(connection: AsyncConnection, order_id: int, seat_ids: list[int]) -> None:
    """將 `pick` 鎖定的座位交給訂單。"""
    await _change(
        connection,
        """
        UPDATE seats SET status = 'held', order_id = :order_id, version = version + 1
        WHERE id = ANY(CAST(:seat_ids AS bigint[])) AND status = 'available'
        """,
        {"order_id": order_id, "seat_ids": seat_ids},
        expected=len(seat_ids),
    )


async def sell(connection: AsyncConnection, order_id: int, *, expected: int) -> None:
    """付款成功後將訂單的座位標示為已售出。"""
    await _change(
        connection,
        """
        UPDATE seats SET status = 'sold', version = version + 1
        WHERE id IN (SELECT seat_id FROM order_items WHERE order_id = :order_id)
          AND order_id = :order_id AND status = 'held'
        """,
        {"order_id": order_id},
        expected=expected,
    )


async def release(connection: AsyncConnection, order_id: int, *, expected: int) -> None:
    """釋放訂單的座位。只處理目前仍屬於此訂單的座位，不會動到已售給其他人的座位。"""
    await _change(
        connection,
        """
        UPDATE seats SET status = 'available', order_id = NULL, version = version + 1
        WHERE id IN (SELECT seat_id FROM order_items WHERE order_id = :order_id)
          AND order_id = :order_id
        """,
        {"order_id": order_id},
        expected=expected,
    )


async def _change(
    connection: AsyncConnection, update: str, parameters: dict[str, object], *, expected: int
) -> None:
    result = await connection.execute(
        text(f"""
            WITH changed AS ({update} RETURNING id, event_id, status, version)
            INSERT INTO seat_events (event_id, seat_id, status, seat_version)
            SELECT event_id, id, status, version FROM changed ORDER BY id
        """),
        parameters,
    )
    if result.rowcount != expected:
        raise SeatStateError(f"預期變更 {expected} 個座位，實際為 {result.rowcount} 個")
