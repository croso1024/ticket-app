"""釋放逾時的訂單，由短週期 worker 定時執行。"""

from sqlalchemy import Row, text

from app.core.checkpoints import Checkpoint, checkpoint
from app.modules.orders import state
from app.runtime import Runtime
from app.worker.runner import process_each

TASK_NAME = "release_expired_orders"

BATCH_SIZE = 100
CONCURRENCY = 5


# 單獨執行時 now() 就是目前時間。不可使用 clock_timestamp()：它的值在查詢途中會改變，
# PostgreSQL 因此無法用它搜尋索引，每次輪詢都要讀過所有尚未到期的訂單
LIST_OVERDUE = """
    SELECT id, event_id, request_id FROM orders
    WHERE status IN ('pending_payment', 'payment_processing') AND hold_expires_at <= now()
    ORDER BY hold_expires_at LIMIT :limit
"""


async def release_expired_orders(runtime: Runtime) -> bool:
    """處理一批已過期限的訂單，回傳是否可能還有下一批。

    這裡只列出編號，不鎖定。每筆訂單各自在一個 transaction 內鎖定、確認狀態並釋放，因此多個 worker
    可以同時執行，中途被終止時也只會撤銷進行中的訂單。
    """
    async with runtime.db.autocommit() as connection:
        result = await connection.execute(text(LIST_OVERDUE), {"limit": BATCH_SIZE})
        overdue = result.all()
    if not overdue:
        return False
    await checkpoint(Checkpoint.ORDER_EXPIRY_LISTED)
    succeeded = await process_each(runtime, TASK_NAME, overdue, _release, concurrency=CONCURRENCY)
    # 有失敗時等待下一次輪詢，避免不斷重試同一筆
    return succeeded and len(overdue) == BATCH_SIZE


async def _release(runtime: Runtime, overdue: Row) -> None:
    async with runtime.db.transaction() as connection:
        order = await state.lock_order(connection, overdue.id, skip_locked=True)
        # 列出之後可能已由其他 worker 或同一人的下單處理，或已付款、取消
        if order is None or not order.is_overdue:
            return
        await checkpoint(Checkpoint.ORDER_EXPIRY_LOCKED)
        await state.expire(connection, order)
    runtime.logs.info("order_expired", order_id=order.id, event_id=order.event_id)
