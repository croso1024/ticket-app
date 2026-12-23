"""活動的區域。變更前必須先以 `lock_event` 鎖定活動，與發布、匯入互斥。"""

from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.errors import AppError, ErrorCode
from app.modules.events.models import ZoneInput


async def save_zones(
    connection: AsyncConnection, event_id: int, zones: Sequence[ZoneInput]
) -> None:
    """新增區域，已有相同代碼時只更新價格，因此座位與原本的順序都不受影響。"""
    await connection.execute(
        text("""
            INSERT INTO event_zones (event_id, zone_code, price)
            VALUES (:event_id, :zone_code, :price)
            ON CONFLICT (event_id, zone_code) DO UPDATE SET price = excluded.price
        """),
        [{"event_id": event_id, **zone.model_dump()} for zone in zones],
    )


async def replace_zones(
    connection: AsyncConnection, event_id: int, zones: Sequence[ZoneInput]
) -> None:
    """改為完整的清單 `zones`。不在清單中的區域會被移除，已有座位時拒絕。"""
    parameters = {"event_id": event_id, "zone_codes": [zone.zone_code for zone in zones]}
    removed = "event_zones.event_id = :event_id AND zone_code <> ALL(CAST(:zone_codes AS text[]))"
    # 座位會隨區域一起刪除，資料庫不會阻止，因此必須先檢查
    has_seats = await connection.scalar(
        text(f"""
            SELECT EXISTS (
                SELECT FROM event_zones JOIN seats ON seats.zone_id = event_zones.id
                WHERE {removed}
            )
        """),
        parameters,
    )
    if has_seats:
        raise AppError(ErrorCode.ZONE_HAS_SEATS)
    await connection.execute(text(f"DELETE FROM event_zones WHERE {removed}"), parameters)
    await save_zones(connection, event_id, zones)
