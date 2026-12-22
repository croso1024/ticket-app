"""活動的資料格式（docs/API.md「活動」）。"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, ValidationInfo, field_validator
from pydantic_core import PydanticCustomError

from app.api.schemas import (
    INTEGER_MAX,
    Line,
    MultilineText,
    RequestBody,
    StrictInteger,
    Timestamp,
)

EventStatus = Literal["draft", "published"]
SaleStatus = Literal["not_published", "ended", "not_started", "on_sale"]

MAX_ZONES = 100
# 一筆訂單最多 4 張再加上服務費，總額仍在 integer 的範圍內
MAX_PRICE = 10_000_000


class ZoneInput(RequestBody):
    zone_code: Annotated[Line, Field(min_length=1, max_length=20)]
    price: Annotated[StrictInteger, Field(ge=0, le=MAX_PRICE)]


class CreateEventRequest(RequestBody):
    title: Annotated[Line, Field(min_length=1, max_length=200)]
    description: Annotated[MultilineText, Field(max_length=5000)] = ""
    category: Annotated[Line, Field(min_length=1, max_length=50)]
    venue: Annotated[Line, Field(min_length=1, max_length=200)]
    sale_starts_at: Timestamp
    sale_ends_at: Timestamp
    zones: Annotated[list[ZoneInput], Field(min_length=1, max_length=MAX_ZONES)]

    @field_validator("sale_ends_at")
    @classmethod
    def _end_after_start(cls, value: datetime, info: ValidationInfo) -> datetime:
        starts_at = info.data.get("sale_starts_at")
        if starts_at is not None and value <= starts_at:
            raise PydanticCustomError("sale_period", "必須晚於開賣時間")
        return value

    @field_validator("zones")
    @classmethod
    def _unique_zone_codes(cls, value: list[ZoneInput]) -> list[ZoneInput]:
        codes = [zone.zone_code for zone in value]
        if len(set(codes)) != len(codes):
            raise PydanticCustomError("duplicate_zone", "區域代碼不可重複")
        return value


class PublishEventRequest(RequestBody):
    version: Annotated[StrictInteger, Field(ge=1, le=INTEGER_MAX)]


class Zone(BaseModel):
    zone_code: str
    price: int


class Event(BaseModel):
    id: int
    title: str
    description: str
    category: str
    venue: str
    status: EventStatus
    # 與 server_time 使用同一個時間點計算
    sale_status: SaleStatus
    sale_starts_at: datetime
    sale_ends_at: datetime
    zones: list[Zone]
    version: int
    created_by: int
    created_at: datetime
    server_time: datetime
