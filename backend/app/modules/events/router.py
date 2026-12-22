"""活動的端點。"""

from app.api.authorization import CurrentUserDep, create_router, requires, requires_login
from app.api.dependencies import RuntimeDep
from app.api.responses import documented_errors
from app.api.schemas import ResourceId
from app.core.errors import ErrorCode
from app.modules.auth.roles import Role
from app.modules.events import service
from app.modules.events.models import CreateEventRequest, Event, PublishEventRequest

router = create_router(prefix="/events", tags=["活動"])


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
