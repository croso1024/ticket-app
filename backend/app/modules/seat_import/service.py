"""建立與查詢匯入 job。執行匯入的背景工作在 jobs.py。"""

import csv
import io
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.api.pagination import decode_cursor, encode_cursor
from app.core.checkpoints import Checkpoint, checkpoint
from app.core.context import current_request_id
from app.core.database import Database
from app.core.errors import AppError, ErrorCode, field_error
from app.modules.auth.service import User
from app.modules.events.service import ensure_can_manage, load_visible_event, lock_event
from app.modules.seat_import.active import ensure_no_active_import
from app.modules.seat_import.models import ImportJob, ImportJobList, ImportJobSummary
from app.modules.seat_import.uploads import Upload

MAX_LISTED_ERRORS = 100
REPORT_PAGE_SIZE = 5_000

_SUMMARY_COLUMNS = """
    id, event_id, file_name, mode, status, phase, total_rows, processed_rows,
    imported_count, error_count, failure_reason, created_at, started_at, finished_at
"""


async def create_import(
    db: Database, user: User, event_id: int, upload: Upload
) -> tuple[ImportJob, bool]:
    """建立 job，回傳 job 與這次是否為新建立。判斷順序見 docs/API.md「匯入 job」。"""
    async with db.transaction() as connection:
        # 同時上傳時於此排隊，因此相同的檔案只會建立一個 job（I7）。發布也使用同一把鎖（I1）
        await lock_event(connection, event_id)
        await checkpoint(Checkpoint.IMPORT_CREATE_LOCKED)
        event = await load_visible_event(connection, user, event_id)
        ensure_can_manage(user, event)
        existing_id = await _find_existing(connection, event_id, upload)
        if existing_id is not None:
            return await _load_job(connection, event_id, existing_id), False
        if event.status != "draft":
            raise AppError(ErrorCode.EVENT_ALREADY_PUBLISHED)
        await ensure_no_active_import(connection, event_id)
        job_id = await _insert_job(connection, event_id, upload)
        return await _load_job(connection, event_id, job_id), True


async def _find_existing(connection: AsyncConnection, event_id: int, upload: Upload) -> int | None:
    """相同檔案的既有 job。

    模式不同時，只有仍在執行或已寫入座位的才算（I3）；因系統錯誤而失敗的一律不算（I15）。
    """
    return await connection.scalar(
        text("""
            SELECT id FROM import_jobs
            WHERE event_id = :event_id
              AND content_hash = :content_hash
              AND file_format = :file_format
              AND failure_reason IS DISTINCT FROM 'internal_error'
              AND (mode = :mode OR status IN ('pending', 'running') OR imported_count > 0)
            ORDER BY (mode = :mode) DESC, id DESC
            LIMIT 1
        """),
        {
            "event_id": event_id,
            "content_hash": upload.content_hash,
            "file_format": upload.file_format,
            "mode": upload.mode,
        },
    )


async def _insert_job(connection: AsyncConnection, event_id: int, upload: Upload) -> int:
    job_id = await connection.scalar(
        text("""
            INSERT INTO import_jobs
                (event_id, file_name, file_format, content_hash, mode, request_id)
            VALUES (:event_id, :file_name, :file_format, :content_hash, :mode, :request_id)
            RETURNING id
        """),
        {
            "event_id": event_id,
            "file_name": upload.file_name,
            "file_format": upload.file_format,
            "content_hash": upload.content_hash,
            "mode": upload.mode,
            "request_id": current_request_id(),
        },
    )
    seq = 0
    async for chunk in upload.chunks():
        await connection.execute(
            text("INSERT INTO import_chunks (job_id, seq, data) VALUES (:job_id, :seq, :data)"),
            {"job_id": job_id, "seq": seq, "data": chunk},
        )
        seq += 1
    return job_id


async def get_import(db: Database, user: User, event_id: int, import_id: int) -> ImportJob:
    async with db.autocommit() as connection:
        await _ensure_can_view(connection, user, event_id)
        return await _load_job(connection, event_id, import_id)


async def list_imports(
    db: Database, user: User, event_id: int, *, limit: int, cursor: str | None
) -> ImportJobList:
    """由新到舊。"""
    filters = {"event_id": event_id}
    before_id = _last_id(decode_cursor(cursor, filters)) if cursor is not None else None
    async with db.autocommit() as connection:
        await _ensure_can_view(connection, user, event_id)
        result = await connection.execute(
            text(f"""
                SELECT {_SUMMARY_COLUMNS} FROM import_jobs
                WHERE event_id = :event_id AND id < COALESCE(:before_id, 9223372036854775807)
                ORDER BY id DESC LIMIT :limit
            """),
            # 多讀一筆，用來判斷是否還有下一頁
            {"event_id": event_id, "before_id": before_id, "limit": limit + 1},
        )
        jobs = [ImportJobSummary.model_validate(dict(row)) for row in result.mappings()]
    has_more = len(jobs) > limit
    jobs = jobs[:limit]
    next_cursor = encode_cursor([jobs[-1].id], filters) if has_more else None
    return ImportJobList(items=jobs, next_cursor=next_cursor)


async def open_error_report(
    db: Database, user: User, event_id: int, import_id: int
) -> AsyncIterator[bytes]:
    """確認可以下載，並回傳報告的內容。呼叫後立即檢查，內容則於讀取時才分批查詢。"""
    job = await get_import(db, user, event_id, import_id)
    if job.finished_at is None:
        raise AppError(ErrorCode.JOB_NOT_READY, details={"status": job.status})
    return _error_report(db, import_id)


async def _error_report(db: Database, import_id: int) -> AsyncIterator[bytes]:
    # BOM 讓 Excel 以 UTF-8 開啟
    yield b"\xef\xbb\xbfrow,reason,message\r\n"
    last_row = 0
    while True:
        # 每批各自取得連線，下載緩慢時不會占用。job 結束後錯誤不再改變，因此結果一致
        async with db.autocommit() as connection:
            result = await connection.execute(
                text("""
                    SELECT row_number, reason, message FROM import_errors
                    WHERE job_id = :job_id AND row_number > :last_row
                    ORDER BY row_number LIMIT :limit
                """),
                {"job_id": import_id, "last_row": last_row, "limit": REPORT_PAGE_SIZE},
            )
            rows = [tuple(row) for row in result]
        if rows:
            page = io.StringIO()
            csv.writer(page).writerows(rows)
            yield page.getvalue().encode()
            last_row = rows[-1][0]
        if len(rows) < REPORT_PAGE_SIZE:
            return


async def _ensure_can_view(connection: AsyncConnection, user: User, event_id: int) -> None:
    ensure_can_manage(user, await load_visible_event(connection, user, event_id))


async def _load_job(connection: AsyncConnection, event_id: int, import_id: int) -> ImportJob:
    """`import_id` 必須屬於此活動，否則可透過自己的活動讀到別人的 job。"""
    result = await connection.execute(
        text(f"""
            SELECT {_SUMMARY_COLUMNS},
                   (
                       SELECT COALESCE(json_agg(listed ORDER BY listed.row), '[]')
                       FROM (
                           SELECT row_number AS row, reason, message FROM import_errors
                           WHERE job_id = import_jobs.id
                           ORDER BY row_number LIMIT {MAX_LISTED_ERRORS}
                       ) AS listed
                   ) AS errors
            FROM import_jobs
            WHERE id = :id AND event_id = :event_id
        """),
        {"id": import_id, "event_id": event_id},
    )
    row = result.mappings().one_or_none()
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return ImportJob.model_validate(dict(row))


def _last_id(position: list[Any]) -> int:
    match position:
        case [int(import_id)] if 0 < import_id < 2**63:
            return import_id
    raise field_error("cursor", "不是有效的 cursor")
