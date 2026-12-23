"""活動的端點。"""

from typing import Annotated

from fastapi import Query, Response
from pydantic import Field

from app.api.authorization import CurrentUserDep, create_router, requires, requires_login
from app.api.dependencies import RuntimeDep
from app.api.pagination import CursorParam, LimitParam
from app.api.responses import documented_errors
from app.api.schemas import Line, ResourceId, Timestamp
from app.core.errors import ErrorCode
from app.modules.auth.roles import Role
from app.modules.events import queries, service
from app.modules.events.models import (
    Category,
    CreateEventRequest,
    Event,
    EventList,
    EventSort,
    EventStatus,
    PublishEventRequest,
    UpdateEventRequest,
)

router = create_router(prefix="/events", tags=["活動"])
admin_router = create_router(prefix="/admin/events", tags=["活動"])

TitleKeyword = Annotated[Line, Field(min_length=1, max_length=200)]


@router.get("", summary="活動列表")
@requires_login
async def list_events(
    user: CurrentUserDep,
    runtime: RuntimeDep,
    status: EventStatus | None = None,
    category: Annotated[Category | None, Query(description="必須完全相同")] = None,
    q: Annotated[TitleKeyword | None, Query(description="標題關鍵字，不分大小寫")] = None,
    mine: Annotated[bool, Query(description="只列出自己建立的活動")] = False,
    sale_starts_from: Annotated[
        Timestamp | None, Query(description="開賣時間的起點，包含此時間")
    ] = None,
    sale_starts_to: Annotated[
        Timestamp | None, Query(description="開賣時間的終點，包含此時間")
    ] = None,
    sort: Annotated[EventSort, Query(description="`-` 代表由新到舊")] = "-created_at",
    limit: LimitParam = 20,
    cursor: CursorParam = None,
) -> EventList:
    """已發布的活動，以及自己的草稿。Admin 可看到所有草稿，Viewer 只能看到已發布的活動。"""
    filters = queries.EventFilters(
        status=status,
        category=category,
        title_keyword=q,
        created_by=user.id if mine else None,
        sale_starts_from=sale_starts_from,
        sale_starts_to=sale_starts_to,
    )
    return await queries.list_events(
        runtime.db, user, filters, sort=sort, limit=limit, cursor=cursor
    )


@router.post("", summary="建立活動草稿", status_code=201)
@requires(Role.ADMIN, Role.USER)
async def create_event(
    body: CreateEventRequest, user: CurrentUserDep, runtime: RuntimeDep
) -> Event:
    event = await service.create_event(runtime.db, user, body)
    runtime.logs.info("event_created", event_id=event.id)
    return event


@router.get("/{event_id}", summary="活動內容", responses=documented_errors(ErrorCode.NOT_FOUND))
@requires_login
async def get_event(event_id: ResourceId, user: CurrentUserDep, runtime: RuntimeDep) -> Event:
    """草稿只有建立者與 Admin 看得到，其他人會得到 `not_found`。"""
    return await service.get_event(runtime.db, user, event_id)


@router.patch(
    "/{event_id}",
    summary="修改活動",
    responses=documented_errors(
        ErrorCode.NOT_FOUND,
        ErrorCode.EVENT_ALREADY_PUBLISHED,
        ErrorCode.VERSION_CONFLICT,
        ErrorCode.IMPORT_IN_PROGRESS,
        ErrorCode.ZONE_HAS_SEATS,
    ),
)
@requires(Role.ADMIN, Role.USER)
async def update_event(
    event_id: ResourceId, body: UpdateEventRequest, user: CurrentUserDep, runtime: RuntimeDep
) -> Event:
    """只限建立者與 Admin。只需提供 `version` 與要修改的欄位。

    `zones` 必須是完整的清單，不在清單中的區域會被移除。發布後不可修改 `zones` 與售票時間。
    """
    event = await service.update_event(runtime.db, user, event_id, body)
    runtime.logs.info("event_updated", event_id=event.id, version=event.version)
    return event


@router.delete(
    "/{event_id}",
    summary="刪除活動",
    status_code=204,
    responses=documented_errors(
        ErrorCode.NOT_FOUND, ErrorCode.EVENT_HAS_ORDERS, ErrorCode.IMPORT_IN_PROGRESS
    ),
)
@requires(Role.ADMIN, Role.USER)
async def delete_event(event_id: ResourceId, user: CurrentUserDep, runtime: RuntimeDep) -> Response:
    """只限建立者與 Admin。只要有過訂單就不可刪除。

    座位、匯入與匯出的紀錄會一起刪除，包含執行中的匯出。

    已刪除的活動再次刪除時回覆 `not_found`，因此重送時可視為已完成。
    """
    await service.delete_event(runtime.db, user, event_id)
    runtime.logs.info("event_deleted", event_id=event_id)
    return Response(status_code=204)


@router.post(
    "/{event_id}/publish",
    summary="發布活動",
    responses=documented_errors(
        ErrorCode.NOT_FOUND,
        ErrorCode.VERSION_CONFLICT,
        ErrorCode.IMPORT_IN_PROGRESS,
        ErrorCode.SALE_PERIOD_ENDED,
        ErrorCode.EVENT_HAS_NO_SEATS,
    ),
)
@requires(Role.ADMIN, Role.USER)
async def publish_event(
    event_id: ResourceId, body: PublishEventRequest, user: CurrentUserDep, runtime: RuntimeDep
) -> Event:
    """只限建立者與 Admin。已發布時回覆 200，不重複處理，也不比對 `version`。"""
    event, newly_published = await service.publish_event(runtime.db, user, event_id, body.version)
    if newly_published:
        runtime.logs.info("event_published", event_id=event.id, version=event.version)
    return event


@admin_router.post(
    "/{event_id}/end-sale",
    summary="提前結束售票",
    responses=documented_errors(ErrorCode.NOT_FOUND, ErrorCode.SALE_NOT_OPEN),
)
@requires(Role.ADMIN)
async def end_sale(event_id: ResourceId, user: CurrentUserDep, runtime: RuntimeDep) -> Event:
    """將售票結束時間改為現在，不可復原。尚未開賣的活動也可使用。

    已結束時回覆 200，不改變時間。草稿回覆 `sale_not_open`。
    """
    event, newly_ended = await service.end_sale(runtime.db, user, event_id)
    if newly_ended:
        runtime.logs.info("event_sale_ended", event_id=event.id, version=event.version)
    return event
