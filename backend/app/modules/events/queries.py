"""活動列表。單一活動的讀取見 service.py。"""

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import text

from app.api.pagination import decode_cursor, encode_cursor
from app.api.schemas import ResourceId, Timestamp
from app.core.database import Database
from app.core.errors import field_error
from app.modules.auth.roles import Role
from app.modules.auth.service import User
from app.modules.events.models import EventContent, EventList, EventSort, EventStatus
from app.modules.events.service import EVENT_COLUMNS

# 最後一筆的排序值與編號
_Position = tuple[datetime, int]
_POSITION = TypeAdapter(tuple[Timestamp, ResourceId])


@dataclass(frozen=True, slots=True)
class EventFilters:
    """None 代表不篩選。"""

    status: EventStatus | None = None
    category: str | None = None
    title_keyword: str | None = None
    created_by: int | None = None
    # 包含起點與終點
    sale_starts_from: datetime | None = None
    sale_starts_to: datetime | None = None


async def list_events(
    db: Database,
    user: User,
    filters: EventFilters,
    *,
    sort: EventSort,
    limit: int,
    cursor: str | None,
) -> EventList:
    """`user` 看得到的活動。翻頁期間的保證見 DESIGN.md 的 E13。"""
    conditions = asdict(filters) | {"sort": sort}
    after = _parse_position(decode_cursor(cursor, conditions)) if cursor is not None else None
    async with db.autocommit() as connection:
        server_time = await connection.scalar(text("SELECT clock_timestamp()"))
        query, parameters = build_list_query(
            user,
            filters,
            sort=sort,
            # 多讀一筆，用來判斷是否還有下一頁
            limit=limit + 1,
            after=after,
            server_time=server_time,
        )
        result = await connection.execute(text(query), parameters)
        events = [EventContent.model_validate(dict(row)) for row in result.mappings()]
    has_more = len(events) > limit
    events = events[:limit]
    next_cursor = None
    if has_more:
        last = events[-1]
        sort_value: datetime = getattr(last, _sort_column(sort))
        next_cursor = encode_cursor([sort_value.isoformat(), last.id], conditions)
    return EventList(items=events, next_cursor=next_cursor, server_time=server_time)


def build_list_query(
    user: User,
    filters: EventFilters,
    *,
    sort: EventSort,
    limit: int,
    after: _Position | None,
    server_time: datetime,
) -> tuple[str, dict[str, Any]]:
    conditions: list[str] = []
    parameters: dict[str, Any] = {"limit": limit, "server_time": server_time}

    def add(condition: str, **values: Any) -> None:
        conditions.append(condition)
        parameters.update(values)

    # 與 service.load_visible_event 的規則相同（E5）
    if user.role is Role.USER:
        add("(events.status = 'published' OR events.created_by = :user_id)", user_id=user.id)
    elif user.role is Role.VIEWER:
        add("events.status = 'published'")

    if filters.status is not None:
        add("events.status = :status", status=filters.status)
    if filters.category is not None:
        add("events.category = :category", category=filters.category)
    if filters.title_keyword is not None:
        # 不使用 LIKE，關鍵字中的 % 與 _ 才會視為一般的文字
        add("strpos(lower(events.title), lower(:keyword)) > 0", keyword=filters.title_keyword)
    if filters.created_by is not None:
        add("events.created_by = :created_by", created_by=filters.created_by)
    if filters.sale_starts_from is not None:
        add("events.sale_starts_at >= :starts_from", starts_from=filters.sale_starts_from)
    if filters.sale_starts_to is not None:
        add("events.sale_starts_at <= :starts_to", starts_to=filters.sale_starts_to)

    column = f"events.{_sort_column(sort)}"
    direction, comparison = ("DESC", "<") if sort.startswith("-") else ("ASC", ">")
    if after is not None:
        add(
            f"({column}, events.id) {comparison} (:after_value, :after_id)",
            after_value=after[0],
            after_id=after[1],
        )
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    query = f"""
        SELECT {EVENT_COLUMNS}
        FROM events CROSS JOIN (SELECT CAST(:server_time AS timestamptz) AS server_time) AS clock
        {where}
        ORDER BY {column} {direction}, events.id {direction}
        LIMIT :limit
    """
    return query, parameters


def _sort_column(sort: EventSort) -> str:
    return sort.removeprefix("-")


def _parse_position(position: Sequence[Any]) -> _Position:
    try:
        return _POSITION.validate_python(position)
    except ValidationError:
        raise field_error("cursor", "不是有效的 cursor") from None
