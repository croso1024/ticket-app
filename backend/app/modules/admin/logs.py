"""以請求編號查詢各服務的日誌（M13）。"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import text

from app.api.pagination import decode_cursor, encode_cursor
from app.api.schemas import ResourceId, Timestamp
from app.core.database import Database
from app.core.errors import field_error
from app.modules.admin.models import LogEntry, LogList

# 最後一筆的時間與編號
_POSITION = TypeAdapter(tuple[Timestamp, ResourceId])


async def list_logs(db: Database, *, request_id: str, limit: int, cursor: str | None) -> LogList:
    """由舊到新，包含此請求引發的其他請求，例如金流回呼。"""
    filters = {"request_id": request_id}
    query, parameters = build_list_query(
        request_id=request_id,
        # 多讀一筆，用來判斷是否還有下一頁
        limit=limit + 1,
        after=_parse_position(decode_cursor(cursor, filters)) if cursor is not None else None,
    )
    async with db.autocommit() as connection:
        rows = (await connection.execute(text(query), parameters)).mappings().all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = None
    if has_more:
        last = rows[-1]
        next_cursor = encode_cursor([last["logged_at"].isoformat(), last["id"]], filters)
    return LogList(
        items=[LogEntry.model_validate(dict(row)) for row in rows], next_cursor=next_cursor
    )


def build_list_query(
    *, request_id: str, limit: int, after: tuple[datetime, int] | None
) -> tuple[str, dict[str, Any]]:
    parameters: dict[str, Any] = {"request_id": request_id, "limit": limit}
    condition = ""
    if after is not None:
        condition = "AND (logged_at, id) > (:after_time, :after_id)"
        parameters |= {"after_time": after[0], "after_id": after[1]}
    query = f"""
        SELECT id, logged_at, service, instance_id, request_id, parent_request_id, level, event,
               payload
        FROM service_logs
        WHERE (request_id = :request_id OR parent_request_id = :request_id) {condition}
        ORDER BY logged_at, id LIMIT :limit
    """
    return query, parameters


def _parse_position(position: Sequence[Any]) -> tuple[datetime, int]:
    try:
        return _POSITION.validate_python(position)
    except ValidationError:
        raise field_error("cursor", "不是有效的 cursor") from None
