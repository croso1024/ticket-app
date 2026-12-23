"""替已提交的座位事件補上同一活動內連續的序號，由短週期 worker 定時執行。

下單的 transaction 只寫入事件而不編號，否則同一活動的所有訂單都要排隊更新同一列
（DESIGN.md「座位事件的序號」）。
"""

from dataclasses import dataclass

from sqlalchemy import text

from app.core.checkpoints import Checkpoint, checkpoint
from app.runtime import Runtime
from app.worker.runner import process_each

TASK_NAME = "number_seat_events"

BATCH_SIZE = 1000
CONCURRENCY = 4

# 每次輪詢都會執行。DISTINCT 會讀過所有尚未編號的事件，因此逐一跳到下一個活動。
# 排序包含 id：只有 seat_events_unnumbered_idx 能提供這個順序，統計資料過舊時也不會選用其他索引
LIST_PENDING_EVENTS = """
    WITH RECURSIVE pending AS (
        (
            SELECT event_id FROM seat_events
            WHERE seq IS NULL ORDER BY event_id, id LIMIT 1
        )
        UNION ALL
        SELECT (
            SELECT event_id FROM seat_events
            WHERE seq IS NULL AND event_id > pending.event_id ORDER BY event_id, id LIMIT 1
        )
        FROM pending WHERE pending.event_id IS NOT NULL
    )
    SELECT event_id FROM pending WHERE event_id IS NOT NULL
"""

# 依 id 編號：同一座位的事件在持有座位鎖時寫入，後一筆的 id 一定較大，且看得到後一筆時
# 必定也看得到前一筆，因此先後順序不會錯。不同座位之間的順序沒有意義
NUMBER_BATCH = """
    WITH pending AS (
        SELECT id FROM seat_events
        WHERE event_id = :event_id AND seq IS NULL ORDER BY id LIMIT :limit
    ), numbered AS (
        SELECT id, row_number() OVER (ORDER BY id) + (
            SELECT coalesce(max(seq), 0) FROM seat_events WHERE event_id = :event_id
        ) AS seq
        FROM pending
    )
    UPDATE seat_events SET seq = numbered.seq
    FROM numbered WHERE seat_events.id = numbered.id
"""


@dataclass(frozen=True, slots=True)
class PendingEvent:
    id: int
    # 一批事件來自許多請求，沒有單一的請求編號
    request_id: None = None


async def number_seat_events(runtime: Runtime) -> bool:
    """每個有待編號事件的活動各處理一批，回傳是否還有下一批。"""
    async with runtime.db.autocommit() as connection:
        result = await connection.scalars(text(LIST_PENDING_EVENTS))
        pending = [PendingEvent(event_id) for event_id in result]
    if not pending:
        return False
    full_batches = 0

    async def number(runtime: Runtime, event: PendingEvent) -> None:
        nonlocal full_batches
        if await _number_batch(runtime, event.id) == BATCH_SIZE:
            full_batches += 1

    succeeded = await process_each(runtime, TASK_NAME, pending, number, concurrency=CONCURRENCY)
    # 有失敗時等待下一次輪詢，避免不斷重試同一批
    return succeeded and full_batches > 0


async def _number_batch(runtime: Runtime, event_id: int) -> int:
    """回傳編號的筆數。其他 worker 正在處理同一活動時為 0。"""
    async with runtime.db.transaction() as connection:
        # 同一活動同時只能有一個 worker 編號。鎖定與編號必須是兩個敘述：同一個敘述讀到的資料
        # 可能早於取得鎖的時間，會重複使用另一個 worker 剛提交的序號
        acquired = await connection.scalar(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:name, 0))"),
            {"name": f"{TASK_NAME}:{event_id}"},
        )
        if not acquired:
            return 0
        result = await connection.execute(
            text(NUMBER_BATCH), {"event_id": event_id, "limit": BATCH_SIZE}
        )
        await checkpoint(Checkpoint.SEAT_EVENTS_NUMBERED)
        return result.rowcount
