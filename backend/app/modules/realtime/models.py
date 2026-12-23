"""座位配置與座位狀態的格式（docs/API.md「座位配置」、「座位狀態」），供 API 文件與測試使用。"""

from typing import Literal

from pydantic import BaseModel


class LayoutSeat(BaseModel):
    seat_id: int
    seat_number: int


class LayoutRow(BaseModel):
    row_label: str
    seats: list[LayoutSeat]


class LayoutZone(BaseModel):
    zone_code: str
    rows: list[LayoutRow]


class SeatLayout(BaseModel):
    event_id: int
    zones: list[LayoutZone]


class SeatState(BaseModel):
    seat_id: int
    status: Literal["available", "held", "sold"]
    version: int


class SeatSnapshot(BaseModel):
    event_id: int
    # 尚無事件時為 0
    seq: int
    seats: list[SeatState]
