"""座位配置與座位狀態。一場活動有上萬個座位，因此內容只產生與壓縮一次，由同時的請求共用。"""

import asyncio
import gzip
import hashlib
import json
import re
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Row, text

from app.core.database import Database, query_deadline
from app.modules.realtime.shared_reads import SharedReads

# 10,000 個座位的配置壓縮後約 30KB
MAX_CACHED_LAYOUTS = 32
# 所有觀看者共用同一次讀取，因此不可一直等待
READ_TIMEOUT_SECONDS = 5.0

_SELECT_LAYOUT = text("""
    SELECT event_zones.zone_code, seats.row_label,
           array_agg(seats.id ORDER BY seats.seat_number) AS seat_ids,
           array_agg(seats.seat_number ORDER BY seats.seat_number) AS seat_numbers
    FROM event_zones LEFT JOIN seats ON seats.zone_id = event_zones.id
    WHERE event_zones.event_id = :event_id
    GROUP BY event_zones.id, seats.row_label
    ORDER BY event_zones.id
""")

# - 序號與座位狀態在同一個敘述讀取，因此取自同一個快照。快照內的座位可能已包含尚未編號的變更，
#   之後收到該事件時，客戶端會因 version 沒有較新而忽略。
# - 直接組成 JSON 文字，不逐列轉為 Python 物件：10,000 個座位的 CPU 時間由 7 ms 降為 0.6 ms。
#   內容只有整數與固定的狀態名稱，不需要跳脫。
SELECT_STATUS = """
    SELECT '{"event_id":' || CAST(:event_id AS bigint)
        || ',"seq":' || (
            SELECT coalesce(max(seq), 0) FROM seat_events WHERE event_id = :event_id
        )
        || ',"seats":[' || coalesce((
            SELECT string_agg(
                '{"seat_id":' || id || ',"status":"' || status || '","version":' || version || '}',
                ',' ORDER BY id
            )
            FROM seats WHERE event_id = :event_id
        ), '') || ']}'
"""


@dataclass(frozen=True, slots=True)
class CompressedJson:
    gzipped: bytes
    # 由內容計算，內容相同時相同
    etag: str

    @property
    def content(self) -> bytes:
        return gzip.decompress(self.gzipped)


class SeatMaps:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._layout_reads = SharedReads(self._read_layout)
        self._status_reads = SharedReads(self._read_status)
        # 發布後座位不再改變，因此不需要失效的機制
        self._layouts: OrderedDict[int, CompressedJson] = OrderedDict()

    async def get_layout(self, event_id: int, *, is_published: bool) -> CompressedJson:
        """`is_published` 必須在呼叫之前讀取，草稿的座位仍可能增加，因此不保留。"""
        layout = self._layouts.get(event_id)
        if layout is None:
            layout = await self._layout_reads.get(event_id)
        if is_published:
            self._layouts[event_id] = layout
            self._layouts.move_to_end(event_id)
            if len(self._layouts) > MAX_CACHED_LAYOUTS:
                self._layouts.popitem(last=False)
        return layout

    async def get_status(self, event_id: int) -> CompressedJson:
        return await self._status_reads.get(event_id)

    async def _read_layout(self, event_id: int) -> CompressedJson:
        async with query_deadline(READ_TIMEOUT_SECONDS), self._db.autocommit() as connection:
            rows = (await connection.execute(_SELECT_LAYOUT, {"event_id": event_id})).all()
        # 座位很多時需要數十毫秒，期間不可擋住其他請求
        return await asyncio.to_thread(lambda: _compress(_build_layout(event_id, rows), level=6))

    async def _read_status(self, event_id: int) -> CompressedJson:
        async with query_deadline(READ_TIMEOUT_SECONDS), self._db.autocommit() as connection:
            content = await connection.scalar(text(SELECT_STATUS), {"event_id": event_id})
        # 每次都重新產生，因此使用最快的壓縮：475KB 縮為約 50KB，不到 1 ms
        return await asyncio.to_thread(_compress, content, level=1)


def _build_layout(event_id: int, rows: Sequence[Row]) -> str:
    zones: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        zone = zones.setdefault(row.zone_code, [])
        # 沒有座位的區域也要列出，此時只有一列且 row_label 為空
        if row.row_label is not None:
            seats = zip(row.seat_ids, row.seat_numbers, strict=True)
            zone.append(
                {
                    "row_label": row.row_label,
                    "seats": [{"seat_id": id_, "seat_number": number} for id_, number in seats],
                }
            )
    for zone in zones.values():
        zone.sort(key=lambda row: natural_key(row["row_label"]))
    layout = {
        "event_id": event_id,
        "zones": [{"zone_code": code, "rows": zone} for code, zone in zones.items()],
    }
    return json.dumps(layout, ensure_ascii=False, separators=(",", ":"))


def natural_key(label: str) -> tuple[list[str | int], str]:
    """自然順序：`2` 在 `10` 之前。數值相同時（`1` 與 `01`）依文字排列。"""
    # 分割的結果由文字開始，與數字交錯，因此相同位置的型別一定相同
    parts = re.split(r"(\d+)", label)
    return [int(part) if index % 2 else part for index, part in enumerate(parts)], label


def _compress(content: str, *, level: int) -> CompressedJson:
    encoded = content.encode()
    digest = hashlib.sha256(encoded).hexdigest()[:32]
    # 不寫入時間，相同的內容才會得到相同的結果
    return CompressedJson(gzip.compress(encoded, level, mtime=0), f'"{digest}"')
