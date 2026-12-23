"""建立、查詢、下載與刪除報表。產生報表的背景工作在 jobs.py。"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, NoReturn

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.api.pagination import decode_cursor, encode_cursor
from app.core.context import current_request_id
from app.core.database import Database
from app.core.errors import AppError, ErrorCode, field_error
from app.modules.auth.roles import Role
from app.modules.auth.service import User
from app.modules.events.service import ensure_can_manage, load_visible_event
from app.modules.reports.models import ExportJob, ExportJobList

_JOB_COLUMNS = """
    id, event_id, timezone, status, total_rows, processed_rows, failure_reason,
    created_at, started_at, finished_at, expires_at
"""
# 每人未完成的匯出上限，所有活動合計（P13）。too_many_exports 的訊息也包含此數字
MAX_UNFINISHED_EXPORTS = 3
SELECT_UNFINISHED_OF_USER = f"""
    SELECT {_JOB_COLUMNS} FROM export_jobs
    WHERE created_by = :user_id AND status IN ('pending', 'running')
"""
# 只有 Admin 可看到別人建立的 job
_VISIBLE_JOBS = "event_id = :event_id AND (:sees_all OR created_by = :user_id)"


class ExportFileMissingError(Exception):
    """下載途中檔案的分段消失。已開始回應，只能中斷連線，讓瀏覽器得知下載失敗。"""


class ExportDeletedError(ExportFileMissingError):
    """分段消失的原因是 job 被刪除，不是檔案損壞。日誌的 error_type 因此不同。"""


@dataclass(frozen=True, slots=True)
class ReportFile:
    size: int
    chunks: AsyncIterator[bytes]


async def create_export(
    db: Database, user: User, event_id: int, timezone: str
) -> tuple[ExportJob, bool]:
    """建立 job，回傳 job 與這次是否為新建立。

    同一人對同一活動與時區已有未完成的 job 時沿用（P6），即使已達數量上限（P13）。
    """
    async with db.transaction() as connection:
        # 避免活動在檢查之後被刪除，寫入 job 時才因外鍵失敗
        await connection.execute(
            text("SELECT id FROM events WHERE id = :id FOR KEY SHARE"), {"id": event_id}
        )
        await _ensure_can_view(connection, user, event_id)
        await _lock_exports_of(connection, user)
        unfinished = await _load_unfinished(connection, user)
        for job in unfinished:
            if (job.event_id, job.timezone) == (event_id, timezone):
                return job, False
        if len(unfinished) >= MAX_UNFINISHED_EXPORTS:
            raise AppError(ErrorCode.TOO_MANY_EXPORTS, details={"limit": MAX_UNFINISHED_EXPORTS})
        result = await connection.execute(
            text(f"""
                INSERT INTO export_jobs (event_id, created_by, timezone, request_id)
                VALUES (:event_id, :user_id, :timezone, :request_id)
                RETURNING {_JOB_COLUMNS}
            """),
            {
                "event_id": event_id,
                "user_id": user.id,
                "timezone": timezone,
                "request_id": current_request_id(),
            },
        )
        return _job(result.one()), True


async def delete_export(db: Database, user: User, event_id: int, export_id: int) -> None:
    """刪除任何狀態的 job，分段由外鍵一併刪除（P14）。

    不通知執行中的 worker：它在下一次寫入時會發現 job 已不存在而停止。
    """
    async with db.transaction() as connection:
        await _ensure_can_view(connection, user, event_id)
        deleted_id = await connection.scalar(
            text(f"DELETE FROM export_jobs WHERE id = :id AND {_VISIBLE_JOBS} RETURNING id"),
            {"id": export_id, **_visibility(user, event_id)},
        )
        if deleted_id is None:
            raise AppError(ErrorCode.NOT_FOUND)


async def get_export(db: Database, user: User, event_id: int, export_id: int) -> ExportJob:
    async with db.autocommit() as connection:
        await _ensure_can_view(connection, user, event_id)
        return await _load_job(connection, user, event_id, export_id)


async def list_exports(
    db: Database, user: User, event_id: int, *, limit: int, cursor: str | None
) -> ExportJobList:
    """由新到舊。"""
    filters = {"event_id": event_id}
    before_id = _last_id(decode_cursor(cursor, filters)) if cursor is not None else None
    async with db.autocommit() as connection:
        await _ensure_can_view(connection, user, event_id)
        result = await connection.execute(
            text(f"""
                SELECT {_JOB_COLUMNS} FROM export_jobs
                WHERE {_VISIBLE_JOBS} AND id < COALESCE(:before_id, 9223372036854775807)
                ORDER BY id DESC LIMIT :limit
            """),
            # 多讀一筆，用來判斷是否還有下一頁
            {**_visibility(user, event_id), "before_id": before_id, "limit": limit + 1},
        )
        jobs = [_job(row) for row in result]
    has_more = len(jobs) > limit
    jobs = jobs[:limit]
    next_cursor = encode_cursor([jobs[-1].id], filters) if has_more else None
    return ExportJobList(items=jobs, next_cursor=next_cursor)


async def open_report(db: Database, user: User, event_id: int, export_id: int) -> ReportFile:
    """確認可以下載。內容於讀取時才分段查詢。"""
    async with db.autocommit() as connection:
        await _ensure_can_view(connection, user, event_id)
        job = await _load_job(connection, user, event_id, export_id)
        if job.status != "succeeded":
            raise AppError(ErrorCode.JOB_NOT_READY, details={"status": job.status})
        result = await connection.execute(
            text("""
                SELECT CASE WHEN expires_at > clock_timestamp() THEN file_size END AS file_size
                FROM export_jobs WHERE id = :id
            """),
            {"id": export_id},
        )
        file = result.one_or_none()
    if file is None:
        # 在上方的讀取之後被刪除，不可回覆為過期
        raise AppError(ErrorCode.NOT_FOUND)
    if file.file_size is None:
        raise AppError(ErrorCode.EXPORT_EXPIRED)
    return ReportFile(file.file_size, _read_chunks(db, export_id, file.file_size))


async def _read_chunks(db: Database, export_id: int, size: int) -> AsyncIterator[bytes]:
    seq = sent = 0
    while sent < size:
        # 每段各自取得連線，下載緩慢時不會占用
        async with db.autocommit() as connection:
            chunk = await connection.scalar(
                text("SELECT data FROM export_chunks WHERE job_id = :job_id AND seq = :seq"),
                {"job_id": export_id, "seq": seq},
            )
            if chunk is None:
                await _raise_missing(connection, export_id, seq)
        yield chunk
        sent += len(chunk)
        seq += 1


async def _raise_missing(connection: AsyncConnection, export_id: int, seq: int) -> NoReturn:
    found = await connection.scalar(
        text("SELECT id FROM export_jobs WHERE id = :id"), {"id": export_id}
    )
    if found is None:
        raise ExportDeletedError(f"匯出 {export_id} 在下載途中被刪除")
    raise ExportFileMissingError(f"匯出 {export_id} 缺少第 {seq} 段")


async def _lock_exports_of(connection: AsyncConnection, user: User) -> None:
    """讓同一人的建立依序執行，直到 transaction 結束。

    之後必須以另一個敘述讀取 job。同一個敘述的快照可能早於前一個請求的提交，會看不到它建立的 job。
    """
    await connection.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:name, 0))"),
        {"name": f"exports_of_user:{user.id}"},
    )


async def _load_unfinished(connection: AsyncConnection, user: User) -> list[ExportJob]:
    result = await connection.execute(text(SELECT_UNFINISHED_OF_USER), {"user_id": user.id})
    return [_job(row) for row in result]


async def _ensure_can_view(connection: AsyncConnection, user: User, event_id: int) -> None:
    """報表權限：Admin、活動建立者，以及 Viewer（只限已發布的活動）。

    角色可能在匯出後改變，因此查詢、下載與刪除時都必須重新檢查。
    """
    event = await load_visible_event(connection, user, event_id)
    if user.role is not Role.VIEWER:
        ensure_can_manage(user, event)


async def _load_job(
    connection: AsyncConnection, user: User, event_id: int, export_id: int
) -> ExportJob:
    """`export_id` 必須屬於此活動，否則可透過自己的活動讀到別人的報表。"""
    result = await connection.execute(
        text(f"SELECT {_JOB_COLUMNS} FROM export_jobs WHERE id = :id AND {_VISIBLE_JOBS}"),
        {"id": export_id, **_visibility(user, event_id)},
    )
    row = result.one_or_none()
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return _job(row)


def _job(row: Row) -> ExportJob:
    return ExportJob.model_validate(row._mapping)


def _visibility(user: User, event_id: int) -> dict[str, Any]:
    return {"event_id": event_id, "user_id": user.id, "sees_all": user.role is Role.ADMIN}


def _last_id(position: list[Any]) -> int:
    match position:
        case [int(export_id)] if 0 < export_id < 2**63:
            return export_id
    raise field_error("cursor", "不是有效的 cursor")
