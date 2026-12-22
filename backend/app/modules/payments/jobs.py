"""主動查詢付款結果（B21）與執行退款（B20），由短週期 worker 定時執行。

領取時先將下次執行的時間往後延並提交，之後才呼叫金流服務，因此呼叫期間不持有任何鎖。
程序在途中被終止時，到了下次執行的時間會重新領取；查詢與退款都可重複呼叫。
"""

from collections.abc import Sequence

from sqlalchemy import Row, text

from app.core.checkpoints import Checkpoint, checkpoint
from app.modules.payments.gateway import PaymentGatewayError
from app.modules.payments.service import apply_payment_result
from app.runtime import Runtime
from app.worker.runner import process_each

QUERY_TASK_NAME = "query_payment_results"
REFUND_TASK_NAME = "refund_payments"

# 整批同時呼叫，最慢只需等待一次金流服務的逾時，不會超過下次執行的時間
BATCH_SIZE = 20

# 不可使用 clock_timestamp()，理由見 app/modules/orders/expiry.py
SELECT_DUE = """
    SELECT id FROM payments
    WHERE status = :status AND next_attempt_at <= now()
    ORDER BY next_attempt_at LIMIT :limit
    FOR UPDATE SKIP LOCKED
"""

_CLAIM_QUERY = f"""
    WITH due AS MATERIALIZED ({SELECT_DUE})
    UPDATE payments SET next_attempt_at = now() + make_interval(secs => :interval)
    FROM due WHERE payments.id = due.id
    RETURNING payments.id, payments.order_id, payments.request_id
"""

# 間隔由 10 秒開始每次加倍，最長 5 分鐘
_CLAIM_REFUND = f"""
    WITH due AS MATERIALIZED ({SELECT_DUE})
    UPDATE payments
    SET refund_attempts = refund_attempts + 1,
        next_attempt_at = now()
            + LEAST(10 * power(2, LEAST(refund_attempts, 10)), 300) * interval '1 second'
    FROM due WHERE payments.id = due.id
    RETURNING payments.id, payments.order_id, payments.request_id, payments.refund_attempts
"""


async def query_payment_results(runtime: Runtime) -> bool:
    """查詢過久沒有結果的付款，包含訂單已逾時的付款。回傳是否可能還有下一批。"""
    interval = runtime.settings.payment_query_interval_seconds
    claimed = await _claim(runtime, _CLAIM_QUERY, status="processing", interval=interval)
    if not claimed:
        return False
    await checkpoint(Checkpoint.PAYMENT_QUERY_CLAIMED)
    await process_each(runtime, QUERY_TASK_NAME, claimed, _query, concurrency=BATCH_SIZE)
    return len(claimed) == BATCH_SIZE


async def _query(runtime: Runtime, payment: Row) -> None:
    try:
        result = await runtime.payments.get_result(
            payment_id=payment.id, request_id=payment.request_id
        )
    except PaymentGatewayError:
        # 已由 gateway 記錄。付款維持處理中，下次再查詢
        return
    await apply_payment_result(runtime, payment.id, result)


async def refund_payments(runtime: Runtime) -> bool:
    """執行待處理的退款。回傳是否可能還有下一批。"""
    claimed = await _claim(runtime, _CLAIM_REFUND, status="refund_pending")
    if not claimed:
        return False
    await process_each(runtime, REFUND_TASK_NAME, claimed, _refund, concurrency=BATCH_SIZE)
    return len(claimed) == BATCH_SIZE


async def _refund(runtime: Runtime, payment: Row) -> None:
    details = {
        "payment_id": payment.id,
        "order_id": payment.order_id,
        "attempts": payment.refund_attempts,
    }
    try:
        await runtime.payments.refund(payment_id=payment.id, request_id=payment.request_id)
    except PaymentGatewayError:
        runtime.logs.warning("payment_refund_failed", **details)
        return
    await checkpoint(Checkpoint.REFUND_COMPLETED)
    async with runtime.db.autocommit() as connection:
        await connection.execute(
            text("""
                UPDATE payments SET status = 'refunded', next_attempt_at = NULL
                WHERE id = :id AND status = 'refund_pending'
            """),
            {"id": payment.id},
        )
    runtime.logs.info("payment_refunded", **details)


async def _claim(runtime: Runtime, statement: str, **parameters: object) -> Sequence[Row]:
    async with runtime.db.autocommit() as connection:
        result = await connection.execute(text(statement), {"limit": BATCH_SIZE, **parameters})
        return result.all()
