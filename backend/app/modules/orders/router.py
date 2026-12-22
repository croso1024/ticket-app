"""訂單的端點。"""

import re
from typing import Annotated

from fastapi import Header, Query, Response

from app.api.authorization import CurrentUserDep, create_router, requires
from app.api.dependencies import RuntimeDep
from app.api.pagination import CursorParam, LimitParam
from app.api.responses import documented_errors
from app.api.schemas import ResourceId
from app.core.errors import AppError, ErrorCode, field_error
from app.modules.auth.roles import Role
from app.modules.orders import queries, service
from app.modules.orders.idempotency import REPLAYED_HEADER
from app.modules.orders.models import CreateOrderRequest, Order, OrderList, OrderStatus

router = create_router(prefix="/orders", tags=["訂單與付款"])
admin_router = create_router(prefix="/admin/orders", tags=["訂單與付款"])

IDEMPOTENCY_HEADER = "Idempotency-Key"
_IDEMPOTENCY_KEY = re.compile(r"[\x21-\x7e]{1,64}")

IdempotencyKeyHeader = Annotated[
    str | None,
    Header(
        alias=IDEMPOTENCY_HEADER,
        description="必填，1～64 個可見的 ASCII 字元，建議使用 UUID。重送時沿用相同的值",
    ),
]
EventFilter = Annotated[ResourceId | None, Query(description="只列出此活動的訂單")]
StatusFilter = Annotated[list[OrderStatus], Query(description="可重複指定")]


@router.post(
    "",
    summary="鎖定座位並建立訂單",
    status_code=201,
    responses=documented_errors(
        ErrorCode.IDEMPOTENCY_KEY_REQUIRED,
        ErrorCode.NOT_FOUND,
        ErrorCode.IDEMPOTENCY_IN_PROGRESS,
        ErrorCode.SALE_NOT_OPEN,
        ErrorCode.PURCHASE_LIMIT_EXCEEDED,
        ErrorCode.SEATS_UNAVAILABLE,
    ),
)
@requires(Role.ADMIN, Role.USER)
async def create_order(
    body: CreateOrderRequest,
    user: CurrentUserDep,
    runtime: RuntimeDep,
    response: Response,
    idempotency_key: IdempotencyKeyHeader = None,
) -> Order:
    """提供 `seat_ids` 指定座位，或以 `zone_code` 與 `quantity` 由系統配位。

    相同的 `Idempotency-Key` 重送時回傳第一次的結果，並帶有 `Idempotency-Replayed` 標頭；
    用於不同的內容時回覆 422 `idempotency_key_reused`。
    """
    key = _parse_idempotency_key(idempotency_key)
    order, is_replayed = await service.create_order(runtime, user, key, body)
    if is_replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return order


@router.get("", summary="自己的訂單")
@requires(Role.ADMIN, Role.USER)
async def list_own_orders(
    user: CurrentUserDep,
    runtime: RuntimeDep,
    event_id: EventFilter = None,
    status: StatusFilter = [],  # noqa: B006 - FastAPI 不會修改預設值
    limit: LimitParam = 20,
    cursor: CursorParam = None,
) -> OrderList:
    """由新到舊。Admin 也只會看到自己的訂單。"""
    return await queries.list_orders(
        runtime.db,
        user_id=user.id,
        event_id=event_id,
        statuses=status,
        limit=limit,
        cursor=cursor,
    )


@router.get("/{order_id}", summary="訂單內容", responses=documented_errors(ErrorCode.NOT_FOUND))
@requires(Role.ADMIN, Role.USER)
async def get_order(order_id: ResourceId, user: CurrentUserDep, runtime: RuntimeDep) -> Order:
    """只限本人與 Admin，其他人會得到 `not_found`。"""
    return await queries.get_order(runtime.db, user, order_id)


@router.post(
    "/{order_id}/cancel",
    summary="取消訂單",
    responses=documented_errors(
        ErrorCode.NOT_FOUND,
        ErrorCode.PAYMENT_IN_PROGRESS,
        ErrorCode.ORDER_EXPIRED,
        ErrorCode.CANCELLATION_NOT_ALLOWED,
    ),
)
@requires(Role.ADMIN, Role.USER)
async def cancel_order(order_id: ResourceId, user: CurrentUserDep, runtime: RuntimeDep) -> Order:
    """已付款時全額退款，退款由背景工作執行。已取消時回覆 200，不重複處理。

    售票結束後，已付款的訂單只能由 Admin 取消。
    """
    return await service.cancel_order(runtime, user, order_id)


@admin_router.get("", summary="所有人的訂單")
@requires(Role.ADMIN)
async def list_all_orders(
    runtime: RuntimeDep,
    user_id: Annotated[ResourceId | None, Query(description="只列出此使用者的訂單")] = None,
    event_id: EventFilter = None,
    status: StatusFilter = [],  # noqa: B006 - FastAPI 不會修改預設值
    limit: LimitParam = 20,
    cursor: CursorParam = None,
) -> OrderList:
    """由新到舊。"""
    return await queries.list_orders(
        runtime.db,
        user_id=user_id,
        event_id=event_id,
        statuses=status,
        limit=limit,
        cursor=cursor,
    )


def _parse_idempotency_key(value: str | None) -> str:
    if value is None:
        raise AppError(ErrorCode.IDEMPOTENCY_KEY_REQUIRED)
    if _IDEMPOTENCY_KEY.fullmatch(value) is None:
        raise field_error(IDEMPOTENCY_HEADER, "必須是 1～64 個可見的 ASCII 字元")
    return value
