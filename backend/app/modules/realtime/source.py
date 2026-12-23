"""即時推送所需的資料，全部由此取得。

副本數增加、輪詢的成本過高時，可改由 Redis 等 Broker 提供（docs/ARCHITECTURE.md「擴充點」）。
"""

from collections.abc import Collection, Mapping
from itertools import groupby

from sqlalchemy import text

from app.core.database import Database
from app.modules.realtime.channel import SeatEvent

# 每場活動每次最多讀取的事件數，也是一則訊息最多包含的座位數
READ_LIMIT = 1000

# 以一個查詢取得所有有人觀看的活動，查詢次數不隨活動數增加
SELECT_NEW_EVENTS = """
    SELECT watched.event_id, event.*
    FROM unnest(CAST(:event_ids AS bigint[]), CAST(:positions AS bigint[]))
        AS watched (event_id, position)
    CROSS JOIN LATERAL (
        SELECT seq, seat_id, status, seat_version, created_at FROM seat_events
        WHERE event_id = watched.event_id AND seq > watched.position
        ORDER BY seq LIMIT :limit
    ) AS event
    ORDER BY watched.event_id, event.seq
"""

# 最早的一筆即代表等待最久。沒有等待編號的事件時為 NULL，視為沒有延遲
SELECT_DELAYED = """
    SELECT events.id, coalesce((
        SELECT created_at <= now() - make_interval(secs => :threshold)
        FROM seat_events WHERE event_id = events.id AND seq IS NULL
        ORDER BY event_id, id LIMIT 1
    ), false) AS is_delayed
    FROM events WHERE events.id = ANY(CAST(:event_ids AS bigint[]))
"""


class SeatEventSource:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def latest_seq(self, event_id: int) -> int:
        async with self._db.autocommit() as connection:
            return await connection.scalar(
                text("SELECT coalesce(max(seq), 0) FROM seat_events WHERE event_id = :event_id"),
                {"event_id": event_id},
            )

    async def read_new_events(self, positions: Mapping[int, int]) -> dict[int, list[SeatEvent]]:
        """`positions` 為各活動已讀到的序號。只回傳有新事件的活動，並依序號排列。"""
        async with self._db.autocommit() as connection:
            result = await connection.execute(
                text(SELECT_NEW_EVENTS),
                {
                    "event_ids": list(positions),
                    "positions": list(positions.values()),
                    "limit": READ_LIMIT,
                },
            )
            rows = result.all()
        return {
            event_id: [
                SeatEvent(row.seq, row.seat_id, row.status, row.seat_version, row.created_at)
                for row in group
            ]
            for event_id, group in groupby(rows, key=lambda row: row.event_id)
        }

    async def find_delayed(
        self, event_ids: Collection[int], *, threshold_seconds: float
    ) -> dict[int, bool]:
        """各活動是否有等待編號超過上限的事件（R5）。已被刪除的活動不在結果中。"""
        async with self._db.autocommit() as connection:
            result = await connection.execute(
                text(SELECT_DELAYED),
                {"event_ids": list(event_ids), "threshold": threshold_seconds},
            )
            return {row.id: row.is_delayed for row in result}
