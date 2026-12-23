"""活動的區域。變更前必須先以 `lock_event` 鎖定活動，與發布、匯入互斥。"""

from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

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
