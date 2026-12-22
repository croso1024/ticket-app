"""建立訂單。步驟與保護機制的說明見 DESIGN.md「下訂單的保護」。"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.checkpoints import Checkpoint, checkpoint
from app.core.context import current_request_id
from app.core.errors import AppError
from app.modules.auth.service import User
from app.modules.events.service import ensure_on_sale
from app.modules.orders import idempotency, quotas, seats, state
from app.modules.orders.idempotency import IdempotencyKey
from app.modules.orders.models import CreateOrderRequest, Order, service_fee
from app.modules.orders.queries import load_order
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
