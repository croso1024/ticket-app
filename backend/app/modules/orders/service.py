"""建立與取消訂單。下單的步驟與保護機制見 DESIGN.md「下訂單的保護」。"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.checkpoints import Checkpoint, checkpoint
from app.core.context import current_request_id
from app.core.errors import AppError, ErrorCode
from app.modules.auth.roles import Role
from app.modules.auth.service import User
from app.modules.events.service import ensure_on_sale, get_sale_status
from app.modules.orders import idempotency, quotas, seats, state
from app.modules.orders.idempotency import IdempotencyKey
from app.modules.orders.models import CreateOrderRequest, Order, service_fee
from app.modules.orders.queries import can_see, load_order
from app.modules.payments.refunds import request_refund
from app.runtime import Runtime


async def create_order(
    runtime: Runtime, user: User, key: str, request: CreateOrderRequest
) -> tuple[Order, bool]:
    """鎖定座位並建立訂單，回傳訂單與是否為重送的結果。

    座位、額度、訂單、座位事件與冪等的結果都在同一個 transaction 提交。
    """
    idempotency_key = IdempotencyKey(user.id, key, request.content_hash)
    event_id, quantity = request.event_id, request.selection.quantity
    rejection: AppError | None = None
    order: Order | None = None
    expired: list[state.LockedOrder] = []
    async with runtime.db.transaction() as connection:
        await idempotency.lock(connection, idempotency_key)
        saved = await idempotency.find_saved_order(connection, idempotency_key)
        if saved is not None:
            return saved, True
        await checkpoint(Checkpoint.ORDER_KEY_LOCKED)
        try:
            await ensure_on_sale(connection, user, event_id)
            candidates = await seats.find_candidates(connection, event_id, request.selection)
            expired = await _expire_overdue_orders(connection, user, event_id)
            # 失敗時只撤銷限購與座位（B17）
            async with connection.begin_nested():
                await quotas.reserve(
                    connection, user_id=user.id, event_id=event_id, quantity=quantity
                )
                picked = await seats.pick(connection, candidates)
                await checkpoint(Checkpoint.ORDER_SEATS_LOCKED)
        except AppError as error:
            if error.code not in idempotency.SAVED_FAILURES:
                raise
            # 失敗的結果也必須提交，因此離開 transaction 後才丟出
            await idempotency.save_failure(connection, idempotency_key, error)
            rejection = error
        else:
            order = await _insert_order(
                connection, user, event_id, picked, runtime.settings.order_hold_seconds
            )
            await idempotency.save_order(connection, idempotency_key, order)
    # 提交後才計數。重送的請求在此之前已返回，不會重複計算（M7）
    if order is not None:
        runtime.metrics.record_order_created(event_id)
    elif rejection is not None and rejection.code is ErrorCode.SEATS_UNAVAILABLE:
        runtime.metrics.record_seats_unavailable(event_id)
    await checkpoint(Checkpoint.ORDER_CREATED)

    for overdue in expired:
        runtime.logs.info("order_expired", order_id=overdue.id, event_id=event_id)
    if rejection is not None:
        runtime.logs.info("order_rejected", event_id=event_id, code=rejection.code.code)
        raise rejection
    assert order is not None
    runtime.logs.info("order_created", order_id=order.id, event_id=event_id, seats=quantity)
    return order, False


async def _expire_overdue_orders(
    connection: AsyncConnection, user: User, event_id: int
) -> list[state.LockedOrder]:
    """背景工作尚未處理的逾時訂單不可占用額度（B25）。全部鎖定後才開始釋放。"""
    overdue = await state.lock_overdue_orders(connection, user_id=user.id, event_id=event_id)
    for order in overdue:
        await state.expire(connection, order)
    return overdue


async def _insert_order(
    connection: AsyncConnection,
    user: User,
    event_id: int,
    picked: list[seats.PricedSeat],
    hold_seconds: int,
) -> Order:
    subtotal = sum(seat.price for seat in picked)
    fee = service_fee(subtotal)
    # 期限由資料庫的時間計算。使用目前時間而不是 transaction 開始的時間，等待鎖的期間不計入
    order_id = await connection.scalar(
        text("""
            INSERT INTO orders
                (event_id, user_id, subtotal, service_fee, total, request_id,
                 created_at, hold_expires_at)
            SELECT :event_id, :user_id, :subtotal, :service_fee, :total, :request_id,
                   clock.now, clock.now + make_interval(secs => :hold_seconds)
            FROM (SELECT clock_timestamp() AS now) AS clock
            RETURNING id
        """),
        {
            "event_id": event_id,
            "user_id": user.id,
            "subtotal": subtotal,
            "service_fee": fee,
            "total": subtotal + fee,
            "request_id": current_request_id(),
            "hold_seconds": hold_seconds,
        },
    )
    seat_ids = [seat.id for seat in picked]
    await connection.execute(
        text("""
            INSERT INTO order_items (order_id, seat_id, price)
            SELECT :order_id, seat_id, price
            FROM unnest(CAST(:seat_ids AS bigint[]), CAST(:prices AS integer[]))
                AS picked (seat_id, price)
        """),
        {
            "order_id": order_id,
            "seat_ids": seat_ids,
            "prices": [seat.price for seat in picked],
        },
    )
    await seats.hold(connection, order_id, seat_ids)
    order = await load_order(connection, order_id)
    assert order is not None
    return order


async def cancel_order(runtime: Runtime, user: User, order_id: int) -> Order:
    """取消訂單並釋放座位與額度，已付款時全額退款（B8）。已取消時不做任何事，因此可安全地重送。"""
    refunding_payment_id: int | None = None
    async with runtime.db.transaction() as connection:
        order = await state.lock_order(connection, order_id)
        if order is None or not can_see(user, order.user_id):
            raise AppError(ErrorCode.NOT_FOUND)
        await checkpoint(Checkpoint.ORDER_CANCEL_LOCKED)
        is_cancelled = order.status == "cancelled"
        if not is_cancelled:
            await _ensure_cancellable(connection, user, order)
            if order.status == "paid":
                refunding_payment_id = await connection.scalar(
                    text("""
                        SELECT id FROM payments
                        WHERE order_id = :order_id AND status = 'succeeded' FOR UPDATE
                    """),
                    {"order_id": order.id},
                )
                assert refunding_payment_id is not None
                await request_refund(connection, refunding_payment_id)
            await state.cancel(connection, order)
        content = await load_order(connection, order_id)
        assert content is not None
    if not is_cancelled:
        runtime.logs.info(
            "order_cancelled",
            order_id=order.id,
            event_id=order.event_id,
            refunding_payment_id=refunding_payment_id,
        )
    return content


async def _ensure_cancellable(
    connection: AsyncConnection, user: User, order: state.LockedOrder
) -> None:
    if order.is_overdue or order.status == "expired":
        raise AppError(ErrorCode.ORDER_EXPIRED)
    # Admin 同樣必須等待付款結果（A12）
    if order.status == "payment_processing":
        raise AppError(ErrorCode.PAYMENT_IN_PROGRESS)
    # 售票結束後，已付款的訂單只能由 Admin 取消（E9、A11）
    if order.status == "paid" and user.role is not Role.ADMIN:
        if await get_sale_status(connection, order.event_id) != "on_sale":
            raise AppError(ErrorCode.CANCELLATION_NOT_ALLOWED)
