"""活動的資料格式（docs/API.md「活動」）。"""

from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator
from pydantic.functional_validators import AfterValidator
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
# `-` 代表由新到舊
EventSort = Literal["created_at", "-created_at", "sale_starts_at", "-sale_starts_at"]

MAX_ZONES = 100
# 一筆訂單最多 4 張再加上服務費，總額仍在 integer 的範圍內
MAX_PRICE = 10_000_000


class ZoneInput(RequestBody):
    zone_code: Annotated[Line, Field(min_length=1, max_length=20)]
    price: Annotated[StrictInteger, Field(ge=0, le=MAX_PRICE)]


def _unique_zone_codes(zones: list[ZoneInput]) -> list[ZoneInput]:
    codes = [zone.zone_code for zone in zones]
    if len(set(codes)) != len(codes):
        raise PydanticCustomError("duplicate_zone", "區域代碼不可重複")
    return zones


Title = Annotated[Line, Field(min_length=1, max_length=200)]
Description = Annotated[MultilineText, Field(max_length=5000)]
Category = Annotated[Line, Field(min_length=1, max_length=50)]
Venue = Annotated[Line, Field(min_length=1, max_length=200)]
Zones = Annotated[
    list[ZoneInput],
    Field(min_length=1, max_length=MAX_ZONES),
    AfterValidator(_unique_zone_codes),
]
Version = Annotated[StrictInteger, Field(ge=1, le=INTEGER_MAX)]


class _SalePeriod(RequestBody):
    """兩者都提供時，結束必須晚於開始。"""

    @field_validator("sale_ends_at", check_fields=False)
    @classmethod
    def _end_after_start(cls, value: datetime, info: ValidationInfo) -> datetime:
        starts_at = info.data.get("sale_starts_at")
        if starts_at is not None and value <= starts_at:
            raise PydanticCustomError("sale_period", "必須晚於開賣時間")
        return value


class CreateEventRequest(_SalePeriod):
    title: Title
    description: Description = ""
    category: Category
    venue: Venue
    sale_starts_at: Timestamp
    sale_ends_at: Timestamp
    zones: Zones


# 沒有提供的欄位為 None。型別不含 None，因此明確傳入 null 時視為錯誤，不會誤認為沒有提供
_OMITTED: Any = Field(default_factory=lambda: None)


class UpdateEventRequest(_SalePeriod):
    """只包含要修改的欄位，至少一個。"""

    version: Version
    title: Title = _OMITTED
    description: Description = _OMITTED
    category: Category = _OMITTED
    venue: Venue = _OMITTED
    sale_starts_at: Timestamp = _OMITTED
    sale_ends_at: Timestamp = _OMITTED
    zones: Zones = _OMITTED

    @model_validator(mode="after")
    def _has_changes(self) -> Self:
        if self.model_fields_set <= {"version"}:
            raise PydanticCustomError("no_changes", "至少需要一個要修改的欄位")
        return self


class PublishEventRequest(RequestBody):
    version: Version


class Zone(BaseModel):
    zone_code: str
    price: int


class EventContent(BaseModel):
    """活動的內容，不含目前時間。"""

    id: int
    title: str
    description: str
    category: str
    venue: str
    status: EventStatus
    # 與回應的 server_time 使用同一個時間點計算
    sale_status: SaleStatus
    sale_starts_at: datetime
    sale_ends_at: datetime
    zones: list[Zone]
    version: int
    created_by: int
    created_at: datetime


class Event(EventContent):
    server_time: datetime


class EventList(BaseModel):
    items: list[EventContent]
    next_cursor: str | None
    server_time: datetime
