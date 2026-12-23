"""執行匯入，由批次 worker 定時檢查。

執行期間以專用連線持有 job 的鎖，座位也由這條連線寫入。座位、錯誤與 job 的結果在同一個 transaction
提交，因此中途被終止時不留下任何變更，由任一 worker 從頭執行。
"""

import asyncio
import time
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.checkpoints import Checkpoint, checkpoint
from app.core.context import RequestContext, bind_context
from app.core.database import Database
from app.modules.events.service import lock_event
from app.modules.seat_import.models import FailureReason, ImportPhase
from app.modules.seat_import.parser import (
    InvalidFileError,
    ParsedFile,
    ParsingProgress,
    RowError,
    SeatRow,
    TooManyRowsError,
    parse_file,
)
from app.runtime import Runtime

TASK_NAME = "import_seats"
# 開始這麼多次仍沒有結束時不再執行，否則會讓 worker 當掉的檔案將被無限接手，活動也無法發布（I14）
MAX_ATTEMPTS = 5
WRITE_BATCH_SIZE = 10_000
PROGRESS_INTERVAL_SECONDS = 0.5

SELECT_UNFINISHED = """
    SELECT id, request_id FROM import_jobs
    WHERE status IN ('pending', 'running')
    ORDER BY id LIMIT 100
"""


class ImportConflictError(Exception):
    """活動或 job 在匯入期間被改變。有 I1 與 job 的鎖時不應發生，因此視為系統錯誤。"""


@dataclass(slots=True)
class _Outcome:
    failure_reason: FailureReason | None = None
    total_rows: int | None = None
    imported_count: int = 0
    errors: Sequence[RowError] = field(default_factory=list)


async def import_seats(runtime: Runtime) -> bool:
    """執行一個尚未完成、且沒有其他 worker 正在執行的 job。回傳是否可能還有其他 job。"""
    async with runtime.db.autocommit() as connection:
        unfinished = (await connection.execute(text(SELECT_UNFINISHED))).all()
    for listed in unfinished:
        with bind_context(RequestContext(request_id=listed.request_id)):
            async with runtime.db.session_lock(f"import:{listed.id}") as connection:
                if connection is None:
                    continue
                await checkpoint(Checkpoint.IMPORT_RUN_LOCKED)
                job = await _start(runtime.db, listed.id)
                if job is None:
                    continue
                await _run(runtime, connection, job)
                return True
    return False


async def _start(db: Database, job_id: int) -> Row | None:
    """列出之後可能已由其他 worker 完成，因此取得鎖之後必須重新確認。"""
    async with db.autocommit() as connection:
        result = await connection.execute(
            text("""
                UPDATE import_jobs
                SET status = 'running', phase = 'validating', attempts = attempts + 1,
                    started_at = COALESCE(started_at, clock_timestamp()),
                    total_rows = NULL, processed_rows = 0
                WHERE id = :id AND status IN ('pending', 'running')
                RETURNING id, event_id, file_format, mode, attempts
            """),
            {"id": job_id},
        )
        return result.one_or_none()


async def _run(runtime: Runtime, connection: AsyncConnection, job: Row) -> None:
    started = time.perf_counter()
    details = {"import_id": job.id, "event_id": job.event_id, "attempts": job.attempts}
    runtime.logs.info("import_started", **details)
    if job.attempts > MAX_ATTEMPTS:
        async with connection.begin():
            await _finish(connection, job.id, _Outcome(failure_reason="internal_error"))
        runtime.logs.error("import_abandoned", **details)
        return

    zones = await _load_zones(runtime.db, job.event_id)
    parsed: ParsedFile | None = None
    failure: FailureReason | None = None
    try:
        parsed = await _parse(runtime.db, job, zones)
    except InvalidFileError as error:
        failure = "invalid_file"
        details["problem"] = str(error)
    except TooManyRowsError:
        failure = "too_many_rows"

    async with connection.begin():
        if parsed is None:
            outcome = _Outcome(failure_reason=failure)
        else:
            outcome = await _write(runtime.db, connection, job, zones, parsed)
        await _finish(connection, job.id, outcome)
    await checkpoint(Checkpoint.IMPORT_COMMITTED)
    runtime.logs.info(
        "import_finished",
        **details,
        failure_reason=outcome.failure_reason,
        total_rows=outcome.total_rows,
        imported_count=outcome.imported_count,
        error_count=len(outcome.errors),
        duration_ms=round((time.perf_counter() - started) * 1000, 2),
    )


async def _load_zones(db: Database, event_id: int) -> dict[str, int]:
    """代碼與編號。匯入期間不可修改區域（I2）。"""
    async with db.autocommit() as connection:
        result = await connection.execute(
            text("SELECT zone_code, id FROM event_zones WHERE event_id = :event_id"),
            {"event_id": event_id},
        )
        return {row.zone_code: row.id for row in result}


async def _parse(db: Database, job: Row, zones: dict[str, int]) -> ParsedFile:
    """在 thread 內解析，期間 event loop 仍可更新進度與處理停止的訊號。"""
    content = await _load_content(db, job.id)
    progress = ParsingProgress()
    parsing = asyncio.create_task(
        asyncio.to_thread(parse_file, content, job.file_format, zones, progress)
    )
    try:
        while not (await asyncio.wait([parsing], timeout=PROGRESS_INTERVAL_SECONDS))[0]:
            await _update_progress(db, job.id, "validating", progress.processed_rows)
        return parsing.result()
    finally:
        # 停止時 thread 仍在執行，程序必須等它結束
        progress.should_stop = True
        parsing.cancel()
        # 失敗時例外的 traceback 會參照此處的區域變數，而 parsing 又持有該例外。不解除的話，
        # 檔案內容要等到垃圾回收才會釋放
        del parsing


async def _load_content(db: Database, job_id: int) -> bytes:
    async with db.autocommit() as connection:
        result = await connection.execute(
            text("SELECT data FROM import_chunks WHERE job_id = :job_id ORDER BY seq"),
            {"job_id": job_id},
        )
        return b"".join(result.scalars())


async def _write(
    db: Database, connection: AsyncConnection, job: Row, zones: dict[str, int], parsed: ParsedFile
) -> _Outcome:
    """檢查既有的座位並寫入。`connection` 必須在 transaction 內。"""
    # 與發布互斥。座位只在鎖定活動後新增，因此檢查之後不會再出現新的座位
    await lock_event(connection, job.event_id)
    status = await connection.scalar(
        text("SELECT status FROM events WHERE id = :id"), {"id": job.event_id}
    )
    if status != "draft":
        raise ImportConflictError(f"活動的狀態為 {status}")

    existing = await _find_existing_seats(connection, job.event_id, zones, parsed.seats)
    seats = [seat for seat in parsed.seats if seat.row not in existing]
    errors = sorted(
        [*parsed.errors, *(RowError(row, "existing_seat", "座位已存在") for row in existing)]
    )
    await _copy(
        connection,
        "import_errors",
        ("job_id", "row_number", "reason", "message"),
        [(job.id, *error) for error in errors],
    )
    if errors and job.mode == "all_or_nothing":
        return _Outcome("invalid_rows", parsed.total_rows, errors=errors)

    await _update_progress(db, job.id, "writing", 0, parsed.total_rows)
    for start in range(0, len(seats), WRITE_BATCH_SIZE):
        batch = seats[start : start + WRITE_BATCH_SIZE]
        await _copy(
            connection,
            "seats",
            ("event_id", "zone_id", "row_label", "seat_number"),
            [
                (job.event_id, zones[seat.zone_code], seat.row_label, seat.seat_number)
                for seat in batch
            ],
        )
        await checkpoint(Checkpoint.IMPORT_BATCH_WRITTEN)
        await _update_progress(db, job.id, "writing", start + len(batch), parsed.total_rows)
    return _Outcome(None, parsed.total_rows, len(seats), errors)


async def _find_existing_seats(
    connection: AsyncConnection, event_id: int, zones: dict[str, int], seats: Sequence[SeatRow]
) -> set[int]:
    """與既有座位重複的列號。"""
    result = await connection.execute(
        text("""
            SELECT listed.row_number
            FROM unnest(
                CAST(:rows AS integer[]), CAST(:zone_ids AS bigint[]),
                CAST(:row_labels AS text[]), CAST(:seat_numbers AS integer[])
            ) AS listed (row_number, zone_id, row_label, seat_number)
            JOIN seats USING (zone_id, row_label, seat_number)
            WHERE seats.event_id = :event_id
        """),
        {
            "event_id": event_id,
            "rows": [seat.row for seat in seats],
            "zone_ids": [zones[seat.zone_code] for seat in seats],
            "row_labels": [seat.row_label for seat in seats],
            "seat_numbers": [seat.seat_number for seat in seats],
        },
    )
    return set(result.scalars())


async def _finish(connection: AsyncConnection, job_id: int, outcome: _Outcome) -> None:
    """記錄結果。

    必須與座位在同一個 transaction。只提交座位就被終止時，接手的 worker 會將已寫入的座位全部
    誤判為重複。
    """
    result = await connection.execute(
        text("""
            UPDATE import_jobs
            SET status = CASE WHEN CAST(:failure_reason AS text) IS NULL
                              THEN 'succeeded' ELSE 'failed' END,
                failure_reason = CAST(:failure_reason AS text), phase = NULL,
                total_rows = CAST(:total_rows AS integer),
                processed_rows = COALESCE(CAST(:total_rows AS integer), 0),
                imported_count = :imported_count, error_count = :error_count,
                finished_at = clock_timestamp()
            WHERE id = :id AND status = 'running'
        """),
        {
            "id": job_id,
            "failure_reason": outcome.failure_reason,
            "total_rows": outcome.total_rows,
            "imported_count": outcome.imported_count,
            "error_count": len(outcome.errors),
        },
    )
    if result.rowcount != 1:
        raise ImportConflictError("job 已不在執行中")
    # 判斷重複只需要雜湊，不需保留內容
    await connection.execute(
        text("DELETE FROM import_chunks WHERE job_id = :job_id"), {"job_id": job_id}
    )


async def _update_progress(
    db: Database,
    job_id: int,
    phase: ImportPhase,
    processed_rows: int,
    total_rows: int | None = None,
) -> None:
    """必須使用另一條連線，寫入座位的 transaction 提交前，外界才看得到進度。"""
    async with db.autocommit() as connection:
        await connection.execute(
            text("""
                UPDATE import_jobs
                SET phase = :phase, processed_rows = :processed_rows, total_rows = :total_rows
                WHERE id = :id AND status = 'running'
            """),
            {
                "id": job_id,
                "phase": phase,
                "processed_rows": processed_rows,
                "total_rows": total_rows,
            },
        )


async def _copy(
    connection: AsyncConnection, table: str, columns: Sequence[str], records: Sequence[tuple]
) -> None:
    """以 COPY 寫入，使用同一個 transaction。必須已在此 transaction 執行過其他敘述。"""
    raw = await connection.get_raw_connection()
    assert raw.driver_connection is not None
    # SQLAlchemy 於第一個敘述才開始 transaction，直接使用底層的連線時不會自動開始
    assert raw.driver_connection.is_in_transaction()
    await raw.driver_connection.copy_records_to_table(table, columns=columns, records=records)
