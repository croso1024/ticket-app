"""產生報表與清除過期的檔案，由批次 worker 定時檢查。

執行期間以專用連線持有 job 的鎖，job 的變更與檔案內容都由這條連線寫入，因此失去鎖的 worker 無法
再寫入。中途被終止時，由任一 worker 從頭執行。
"""

import asyncio
import shutil
import tempfile
import time
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.checkpoints import Checkpoint, checkpoint
from app.core.context import RequestContext, bind_context
from app.core.database import Database
from app.modules.orders.queries import ORDER_STATUS
from app.modules.reports.workbook import (
    ReportEvent,
    ReportOrder,
    ReportSeat,
    ReportWorkbook,
    ReportZone,
)
from app.runtime import Runtime
from app.worker.runner import process_each

TASK_NAME = "export_orders"
CLEANUP_TASK_NAME = "delete_expired_exports"
CLEANUP_INTERVAL_SECONDS = 60.0
# 與匯入相同（I14）：每次都讓 worker 當掉的 job 不可無限接手
MAX_ATTEMPTS = 5
READ_BATCH_SIZE = 5_000
# 每個下載會在 API 的記憶體保留一段，因此不使用更大的分段
CHUNK_BYTES = 256 * 1024
WORK_DIRECTORY = Path(tempfile.gettempdir()) / "ticket-app-exports"

SELECT_UNFINISHED = """
    SELECT id, request_id FROM export_jobs
    WHERE status IN ('pending', 'running')
    ORDER BY id LIMIT 100
"""
# 到期後就不能再下載（P5）。多保留一小時，讓到期前開始的下載可以完成
SELECT_EXPIRED = """
    SELECT id, request_id FROM export_jobs
    WHERE file_size IS NOT NULL AND expires_at <= now() - interval '1 hour'
    ORDER BY expires_at LIMIT 100
"""
# 每次讀取的成本不可隨訂單或座位的總數增加。OFFSET 0 讓 PostgreSQL 不合併子查詢，因此每張票一定以
# 主鍵尋找座位；直接 JOIN 時，若統計資料過舊，會為每筆訂單讀過整張 seats
SELECT_ORDERS = f"""
    SELECT orders.id, orders.user_id, users.email, {ORDER_STATUS} AS status,
           items.zone_ids, items.row_labels, items.seat_numbers, items.prices,
           orders.subtotal, orders.service_fee, orders.total, orders.created_at,
           (
               SELECT payments.status FROM payments WHERE payments.order_id = orders.id
               ORDER BY payments.id DESC LIMIT 1
           ) AS payment_status
    FROM (
        SELECT * FROM orders
        WHERE event_id = :event_id AND id > :after_id AND id <= :last_id
        ORDER BY id LIMIT :limit
    ) AS orders
    CROSS JOIN (SELECT clock_timestamp() AS server_time) AS clock
    JOIN users ON users.id = orders.user_id
    CROSS JOIN LATERAL (
        SELECT array_agg(seats.zone_id ORDER BY seats.id) AS zone_ids,
               array_agg(seats.row_label ORDER BY seats.id) AS row_labels,
               array_agg(seats.seat_number ORDER BY seats.id) AS seat_numbers,
               array_agg(order_items.price ORDER BY seats.id) AS prices
        FROM order_items
        CROSS JOIN LATERAL (
            SELECT * FROM seats WHERE seats.id = order_items.seat_id OFFSET 0
        ) AS seats
        WHERE order_items.order_id = orders.id
    ) AS items
    ORDER BY orders.id
"""


class ExportCancelledError(Exception):
    """job 已不存在：匯出途中 job 或活動被刪除。"""


async def export_orders(runtime: Runtime) -> bool:
    """執行一個尚未完成、且沒有其他 worker 正在執行的 job。回傳是否可能還有其他 job。"""
    async with runtime.db.autocommit() as connection:
        unfinished = (await connection.execute(text(SELECT_UNFINISHED))).all()
    for listed in unfinished:
        with bind_context(RequestContext(request_id=listed.request_id)):
            async with runtime.db.session_lock(f"export:{listed.id}") as connection:
                if connection is None:
                    continue
                await checkpoint(Checkpoint.EXPORT_RUN_LOCKED)
                job = await _start(connection, listed.id)
                if job is None:
                    continue
                await _run(runtime, connection, job)
                return True
    return False


async def _start(connection: AsyncConnection, job_id: int) -> Row | None:
    """列出之後可能已由其他 worker 完成，因此取得鎖之後必須重新確認。"""
    async with connection.begin():
        result = await connection.execute(
            text("""
                UPDATE export_jobs
                SET status = 'running', attempts = attempts + 1,
                    started_at = COALESCE(started_at, clock_timestamp()),
                    total_rows = NULL, processed_rows = 0
                WHERE id = :id AND status IN ('pending', 'running')
                RETURNING id, event_id, timezone, attempts
            """),
            {"id": job_id},
        )
        job = result.one_or_none()
        if job is not None:
            # 前一個 worker 可能在寫入分段的途中被終止
            await _delete_chunks(connection, job_id)
        return job


async def _run(runtime: Runtime, connection: AsyncConnection, job: Row) -> None:
    started = time.perf_counter()
    details = {"export_id": job.id, "event_id": job.event_id, "attempts": job.attempts}
    runtime.logs.info("export_started", **details)
    if job.attempts > MAX_ATTEMPTS:
        await _abandon(connection, job.id)
        runtime.logs.error("export_abandoned", **details)
        return
    try:
        async with _work_directory(job.id, job.attempts) as directory:
            path, order_count = await _generate(runtime.db, connection, job, directory)
            file_size = await _save(connection, job.id, path)
        await _finish(connection, job.id, order_count, file_size)
    except ExportCancelledError:
        runtime.logs.info("export_cancelled", **details)
        return
    await checkpoint(Checkpoint.EXPORT_COMMITTED)
    runtime.logs.info(
        "export_finished",
        **details,
        total_rows=order_count,
        file_size=file_size,
        duration_ms=round((time.perf_counter() - started) * 1000, 2),
    )


async def _generate(
    db: Database, connection: AsyncConnection, job: Row, directory: Path
) -> tuple[Path, int]:
    """分批讀取訂單並寫入 Excel，回傳完成的檔案與訂單數。

    每批是各自獨立的查詢，不在整個匯出期間持有同一個快照，否則配位會變慢（DESIGN.md「配位使用的
    索引」）。因此先後讀取的訂單不屬於同一個時間點，但每筆只讀取一次，三個工作表都由此累加。

    只讀取開始時已有的編號。座位釋出後再賣出時，新訂單的編號一定更大，因此同一個座位不會出現在
    兩筆有效的訂單。
    """
    async with db.autocommit() as reader:
        event = await _load_event(reader, job.event_id)
        result = await reader.execute(
            text("""
                SELECT clock_timestamp() AS read_from, count(*) AS total,
                       COALESCE(max(id), 0) AS last_id
                FROM orders WHERE event_id = :event_id
            """),
            {"event_id": job.event_id},
        )
        scope = result.one()
    await _update_progress(connection, job.id, 0, scope.total)

    workbook = await _in_thread(ReportWorkbook, directory, event, job.timezone)
    after_id = processed = 0
    while True:
        orders = await _read_orders(db, job.event_id, after_id, scope.last_id)
        if orders:
            await _in_thread(workbook.add_orders, orders)
            after_id = orders[-1].id
            processed += len(orders)
            # 開始後才提交、編號卻較小的訂單也會讀到，因此可能比開始時的筆數多
            await _update_progress(connection, job.id, processed, max(scope.total, processed))
            await checkpoint(Checkpoint.EXPORT_BATCH_WRITTEN)
        if len(orders) < READ_BATCH_SIZE:
            break
    read_until = await _read_clock(db)

    def finish() -> Path:
        return workbook.finish(read_from=scope.read_from, read_until=read_until)

    return await _in_thread(finish), processed


async def _load_event(connection: AsyncConnection, event_id: int) -> ReportEvent:
    result = await connection.execute(
        text("SELECT id, title, venue, sale_starts_at, sale_ends_at FROM events WHERE id = :id"),
        {"id": event_id},
    )
    event = result.one_or_none()
    if event is None:
        raise ExportCancelledError
    zones = await connection.execute(
        text("""
            SELECT event_zones.id, zone_code, price, COALESCE(counted.seats, 0) AS seat_count
            FROM event_zones
            LEFT JOIN (
                SELECT zone_id, count(*) AS seats FROM seats WHERE event_id = :id GROUP BY zone_id
            ) AS counted ON counted.zone_id = event_zones.id
            WHERE event_id = :id ORDER BY event_zones.id
        """),
        {"id": event_id},
    )
    return ReportEvent(**event._mapping, zones=[ReportZone(**zone) for zone in zones.mappings()])


async def _read_orders(
    db: Database, event_id: int, after_id: int, last_id: int
) -> list[ReportOrder]:
    async with db.autocommit() as connection:
        result = await connection.execute(
            text(SELECT_ORDERS),
            {
                "event_id": event_id,
                "after_id": after_id,
                "last_id": last_id,
                "limit": READ_BATCH_SIZE,
            },
        )
        return [
            ReportOrder(
                id=row.id,
                user_id=row.user_id,
                email=row.email,
                status=row.status,
                seats=[
                    ReportSeat(*seat)
                    for seat in zip(
                        row.zone_ids, row.row_labels, row.seat_numbers, row.prices, strict=True
                    )
                ],
                subtotal=row.subtotal,
                service_fee=row.service_fee,
                total=row.total,
                created_at=row.created_at,
                payment_status=row.payment_status,
            )
            for row in result
        ]


async def _read_clock(db: Database) -> datetime:
    async with db.autocommit() as connection:
        return (await connection.execute(text("SELECT clock_timestamp()"))).scalar_one()


async def _save(connection: AsyncConnection, job_id: int, path: Path) -> int:
    """分段寫入資料庫並回傳大小。每段各自提交，避免長時間的 transaction。"""
    seq = size = 0
    with await _in_thread(path.open, "rb") as file:
        while chunk := await _in_thread(file.read, CHUNK_BYTES):
            async with connection.begin():
                # 刪除 job 或活動的一方會等到這段提交
                await _ensure_exists(connection, job_id)
                await connection.execute(
                    text("""
                        INSERT INTO export_chunks (job_id, seq, data) VALUES (:job_id, :seq, :data)
                    """),
                    {"job_id": job_id, "seq": seq, "data": chunk},
                )
            seq += 1
            size += len(chunk)
            await checkpoint(Checkpoint.EXPORT_CHUNK_COMMITTED)
    return size


async def _ensure_exists(connection: AsyncConnection, job_id: int) -> None:
    found = await connection.scalar(
        text("SELECT id FROM export_jobs WHERE id = :id FOR KEY SHARE"), {"id": job_id}
    )
    if found is None:
        raise ExportCancelledError


async def _update_progress(
    connection: AsyncConnection, job_id: int, processed_rows: int, total_rows: int
) -> None:
    async with connection.begin():
        result = await connection.execute(
            text("""
                UPDATE export_jobs SET processed_rows = :processed_rows, total_rows = :total_rows
                WHERE id = :id
            """),
            {"id": job_id, "processed_rows": processed_rows, "total_rows": total_rows},
        )
        if result.rowcount == 0:
            raise ExportCancelledError


async def _finish(
    connection: AsyncConnection, job_id: int, order_count: int, file_size: int
) -> None:
    async with connection.begin():
        result = await connection.execute(
            text("""
                UPDATE export_jobs
                SET status = 'succeeded', total_rows = :order_count, processed_rows = :order_count,
                    file_size = :file_size, finished_at = now(),
                    expires_at = now() + interval '24 hours'
                WHERE id = :id
            """),
            {"id": job_id, "order_count": order_count, "file_size": file_size},
        )
        if result.rowcount == 0:
            raise ExportCancelledError


async def _abandon(connection: AsyncConnection, job_id: int) -> None:
    async with connection.begin():
        await connection.execute(
            text("""
                UPDATE export_jobs
                SET status = 'failed', failure_reason = 'internal_error', finished_at = now()
                WHERE id = :id
            """),
            {"id": job_id},
        )


async def delete_expired_files(runtime: Runtime) -> bool:
    """刪除過期檔案的內容，保留 job 的紀錄。"""
    async with runtime.db.autocommit() as connection:
        expired: Sequence[Row] = (await connection.execute(text(SELECT_EXPIRED))).all()
    if not expired:
        return False
    return await process_each(runtime, CLEANUP_TASK_NAME, expired, _delete_file, concurrency=1)


async def _delete_file(runtime: Runtime, job: Row) -> None:
    async with runtime.db.transaction() as connection:
        await connection.execute(
            text("UPDATE export_jobs SET file_size = NULL WHERE id = :id"), {"id": job.id}
        )
        await _delete_chunks(connection, job.id)
    runtime.logs.info("export_file_deleted", export_id=job.id)


async def _delete_chunks(connection: AsyncConnection, job_id: int) -> None:
    await connection.execute(
        text("DELETE FROM export_chunks WHERE job_id = :job_id"), {"job_id": job_id}
    )


@asynccontextmanager
async def _work_directory(job_id: int, attempt: int) -> AsyncIterator[Path]:
    """只供持有 job 的鎖時使用。先前被終止時留下的檔案一併清除。

    每次執行使用不同的目錄：失去鎖的 worker 可能還不知道已被接手，結束時不可刪除接手者的檔案。
    """
    directory = WORK_DIRECTORY / f"{job_id}-{attempt}"

    def prepare() -> None:
        for leftover in WORK_DIRECTORY.glob(f"{job_id}-*"):
            shutil.rmtree(leftover, ignore_errors=True)
        directory.mkdir(parents=True)

    await _in_thread(prepare)
    try:
        yield directory
    finally:
        await _in_thread(shutil.rmtree, directory, True)


async def _in_thread[Result](function: Callable[..., Result], *arguments: object) -> Result:
    """在 thread 內執行，期間 event loop 仍可處理匯入與停止的訊號。

    thread 無法強制取消，因此被取消時仍等它結束，之後才能刪除它正在使用的檔案。
    """
    running = asyncio.create_task(asyncio.to_thread(function, *arguments))
    try:
        return await asyncio.shield(running)
    except asyncio.CancelledError:
        await asyncio.wait([running])
        raise
