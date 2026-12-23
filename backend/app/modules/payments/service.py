"""開始付款，以及處理付款結果。

付款結果可能來自回呼或主動查詢（B21），兩者都使用 `apply_payment_result`。
呼叫金流服務時不持有任何鎖。
"""

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.checkpoints import Checkpoint, checkpoint
from app.core.context import current_request_id
from app.core.errors import AppError, ErrorCode
from app.modules.auth.service import User
from app.modules.orders import seats, state
from app.modules.orders.models import Order, OrderStatus, PaymentStatus
from app.modules.orders.queries import can_see, get_order
from app.modules.payments.gateway import PaymentGatewayError, PaymentResult
from app.modules.payments.refunds import request_refund
from app.runtime import Runtime


async def start_payment(runtime: Runtime, user: User, order_id: int) -> Order:
    """建立付款並送往金流服務，回傳更新後的訂單。結果之後由回呼或主動查詢取得。"""
    request_id = current_request_id()
    async with runtime.db.transaction() as connection:
        order = await state.lock_order(connection, order_id)
        if order is None or not can_see(user, order.user_id):
            raise AppError(ErrorCode.NOT_FOUND)
        if order.user_id != user.id:
            raise AppError(ErrorCode.FORBIDDEN)
        _ensure_payable(order)
        payment_id = await connection.scalar(
            text("""
                INSERT INTO payments (order_id, amount, request_id, next_attempt_at)
                VALUES (:order_id, :amount, :request_id,
                        clock_timestamp() + make_interval(secs => :query_after))
                RETURNING id
            """),
            {
                "order_id": order.id,
                "amount": order.total,
                "request_id": request_id,
                "query_after": runtime.settings.payment_query_interval_seconds,
            },
        )
        await state.set_status(connection, order, "payment_processing")
    await checkpoint(Checkpoint.PAYMENT_CREATED)
    runtime.logs.info(
        "payment_started", payment_id=payment_id, order_id=order.id, amount=order.total
    )
    try:
        await runtime.payments.create_payment(
            payment_id=payment_id, amount=order.total, request_id=request_id
        )
    except PaymentGatewayError:
        # 已由 gateway 記錄。無法確定對方是否收到，因此付款維持處理中，由主動查詢取得結果（B21）
        pass
    # 呼叫結束後才讀取，回應的 server_time 才不會是等待之前的時間（B24）
    return await get_order(runtime.db, user, order_id)


def _ensure_payable(order: state.LockedOrder) -> None:
    if order.is_overdue or order.status == "expired":
        raise AppError(ErrorCode.ORDER_EXPIRED)
    if order.status == "payment_processing":
        raise AppError(ErrorCode.PAYMENT_IN_PROGRESS)
    if order.status != "pending_payment":
        raise AppError(ErrorCode.ORDER_STATE_CONFLICT, details={"status": order.status})


async def receive_callback(
    runtime: Runtime, *, payment_id: int, result: PaymentResult, amount: int
) -> None:
    """處理簽章已通過驗證的回呼。"""
    async with runtime.db.autocommit() as connection:
        expected = await connection.scalar(
            text("SELECT amount FROM payments WHERE id = :id"), {"id": payment_id}
        )
    if expected is None:
        raise AppError(ErrorCode.NOT_FOUND)
    if expected != amount:
        runtime.logs.error(
            "payment_amount_mismatch", payment_id=payment_id, expected=expected, received=amount
        )
        raise AppError(ErrorCode.PAYMENT_AMOUNT_MISMATCH)
    await apply_payment_result(runtime, payment_id, result)


@dataclass(frozen=True, slots=True)
class _Outcome:
    payment_status: PaymentStatus
    # None 代表訂單不變
    order_status: OrderStatus | None


async def apply_payment_result(runtime: Runtime, payment_id: int, result: PaymentResult) -> None:
    """依付款結果更新付款、訂單與座位。付款已有結果時不做任何事，因此可重複執行。"""
    async with runtime.db.transaction() as connection:
        order_id = await connection.scalar(
            text("SELECT order_id FROM payments WHERE id = :id"), {"id": payment_id}
        )
        order = await state.lock_order(connection, order_id)
        assert order is not None
        status = await connection.scalar(
            text("SELECT status FROM payments WHERE id = :id FOR UPDATE"), {"id": payment_id}
        )
        if status != "processing":
            if (result == "failed") != (status == "failed"):
                # 同一筆付款不應有兩種結果（B22）。可能已向使用者收款，須由人工確認
                runtime.logs.error(
                    "payment_result_conflict",
                    payment_id=payment_id,
                    payment_status=status,
                    received=result,
                )
            return
        await checkpoint(Checkpoint.PAYMENT_RESULT_LOCKED)
        outcome = _decide(order, result)
        await _finish_payment(connection, payment_id, outcome.payment_status)
        match outcome.order_status:
            case "paid":
                await state.set_status(connection, order, "paid")
                await seats.sell(connection, order.id, expected=order.seat_count)
            case "expired":
                await state.expire(connection, order)
            case "pending_payment":
                await state.set_status(connection, order, "pending_payment")
    runtime.logs.info(
        f"payment_{result}",
        payment_id=payment_id,
        order_id=order.id,
        order_status=outcome.order_status or order.status,
    )


def _decide(order: state.LockedOrder, result: PaymentResult) -> _Outcome:
    """以取得鎖之後的狀態與期限判斷（DESIGN.md「同時發生時的處理」）。"""
    waiting = order.status == "payment_processing"
    if waiting and not order.is_overdue:
        if result == "succeeded":
            return _Outcome("succeeded", "paid")
        # 座位保留到原本的期限，期間可再次付款（B5）
        return _Outcome("failed", "pending_payment")
    # 訂單已逾時，成功的付款一律退款（B2）
    return _Outcome(
        "refund_pending" if result == "succeeded" else "failed", "expired" if waiting else None
    )


async def _finish_payment(
    connection: AsyncConnection, payment_id: int, status: PaymentStatus
) -> None:
    if status == "refund_pending":
        await request_refund(connection, payment_id)
        return
    await connection.execute(
        text("""
            UPDATE payments
            SET status = :status, next_attempt_at = NULL,
                succeeded_at = CASE WHEN :is_succeeded THEN clock_timestamp() END
            WHERE id = :id
        """),
        {"id": payment_id, "status": status, "is_succeeded": status == "succeeded"},
    )
