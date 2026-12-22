"""訂單的資料格式（docs/API.md「建立訂單」與「訂單」）。"""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.api.schemas import BIGINT_MAX, Line, RequestBody, StrictInteger

OrderStatus = Literal["pending_payment", "payment_processing", "paid", "cancelled", "expired"]
PaymentStatus = Literal["processing", "succeeded", "failed", "refund_pending", "refunded"]

# 每筆訂單的上限，同時也是每人每場活動的上限（B9）。資料庫的限制見 migration 0004
MAX_SEATS = 4

_Id = Annotated[StrictInteger, Field(ge=1, le=BIGINT_MAX)]


@dataclass(frozen=True, slots=True)
class SeatSelection:
    """指定座位。"""

    seat_ids: tuple[int, ...]

    @property
    def quantity(self) -> int:
        return len(self.seat_ids)


@dataclass(frozen=True, slots=True)
class ZoneSelection:
    """指定區域與張數，由系統配位。"""

    zone_code: str
    quantity: int


class CreateOrderRequest(RequestBody):
    """`seat_ids`，或 `zone_code` 與 `quantity`，兩種擇一。"""

    event_id: _Id
    seat_ids: Annotated[list[_Id], Field(min_length=1, max_length=MAX_SEATS)] | None = None
    zone_code: Annotated[Line, Field(min_length=1, max_length=20)] | None = None
    quantity: Annotated[StrictInteger, Field(ge=1, le=MAX_SEATS)] | None = None

    @field_validator("seat_ids")
    @classmethod
    def _unique_seat_ids(cls, value: list[int] | None) -> list[int] | None:
        if value is not None and len(set(value)) != len(value):
            raise PydanticCustomError("duplicate_seat", "座位不可重複")
        return value

    @model_validator(mode="after")
    def _exactly_one_selection(self) -> Self:
        by_zone = (self.zone_code is not None, self.quantity is not None)
        if (self.seat_ids is None and all(by_zone)) or (self.seat_ids and not any(by_zone)):
            return self
        raise PydanticCustomError(
            "seat_selection", "必須提供 seat_ids，或 zone_code 與 quantity，兩種擇一"
        )

    @property
    def selection(self) -> SeatSelection | ZoneSelection:
        if self.seat_ids is not None:
            # 排序後順序不同的內容視為相同（B18）
            return SeatSelection(tuple(sorted(self.seat_ids)))
        assert self.zone_code is not None and self.quantity is not None
        return ZoneSelection(self.zone_code, self.quantity)

    @property
    def content_hash(self) -> bytes:
        """判斷相同的 idempotency key 是否用於相同的內容（B18）。"""
        selection = self.selection
        content: list[object] = [self.event_id]
        if isinstance(selection, SeatSelection):
            content += ["seats", *selection.seat_ids]
        else:
            content += ["zone", selection.zone_code, selection.quantity]
        return hashlib.sha256(json.dumps(content).encode()).digest()


class OrderEvent(BaseModel):
    id: int
    title: str
    sale_ends_at: datetime


class OrderUser(BaseModel):
    id: int
    email: str


class OrderItem(BaseModel):
    seat_id: int
    zone_code: str
    row_label: str
    seat_number: int
    price: int


class OrderPayment(BaseModel):
    id: int
    status: PaymentStatus


class OrderContent(BaseModel):
    """訂單的內容，不含目前時間。"""

    id: int
    event: OrderEvent
    user: OrderUser
    status: OrderStatus
    items: list[OrderItem]
    subtotal: int
    service_fee: int
    total: int
    hold_expires_at: datetime
    # 最近一次付款
    payment: OrderPayment | None
    created_at: datetime


class Order(OrderContent):
    server_time: datetime


class OrderList(BaseModel):
    items: list[OrderContent]
    next_cursor: str | None
    server_time: datetime


def service_fee(subtotal: int) -> int:
    """票價總和的 5%，四捨五入至整數元。以整數計算，避免浮點數誤差。"""
    return (subtotal * 5 + 50) // 100
