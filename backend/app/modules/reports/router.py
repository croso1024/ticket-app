"""報表的端點。"""

from fastapi import Response
from fastapi.responses import StreamingResponse

from app.api.authorization import CurrentUserDep, create_router, requires_login
from app.api.dependencies import RuntimeDep
from app.api.pagination import CursorParam, LimitParam
from app.api.responses import documented_errors
from app.api.schemas import ResourceId
from app.core.context import mark_file_transfer
from app.core.errors import ErrorCode
from app.modules.reports import service
from app.modules.reports.models import CreateExportRequest, ExportJob, ExportJobList

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

router = create_router(prefix="/events/{event_id}/exports", tags=["報表"])


@router.post(
    "",
    summary="建立匯出 job",
    status_code=202,
    responses={
        200: {"model": ExportJob, "description": "自己尚未完成的相同匯出"},
        **documented_errors(ErrorCode.NOT_FOUND, ErrorCode.TOO_MANY_EXPORTS),
    },
)
@requires_login
async def create_export(
    event_id: ResourceId,
    user: CurrentUserDep,
    runtime: RuntimeDep,
    response: Response,
    body: CreateExportRequest | None = None,
) -> ExportJob:
    """只限活動的建立者、Admin 與 Viewer。報表由背景工作產生，請以回傳的 `id` 查詢進度。

    自己對同一活動與時區已有未完成的匯出時，回覆 200 與既有的 job。
    每人最多 3 個未完成的匯出，所有活動合計。
    """
    request = body or CreateExportRequest()
    job, is_new = await service.create_export(runtime.db, user, event_id, request.timezone)
    if is_new:
        runtime.logs.info("export_created", export_id=job.id, event_id=event_id)
    else:
        response.status_code = 200
    return job


@router.get("", summary="活動的匯出 job", responses=documented_errors(ErrorCode.NOT_FOUND))
@requires_login
async def list_exports(
    event_id: ResourceId,
    user: CurrentUserDep,
    runtime: RuntimeDep,
    limit: LimitParam = 20,
    cursor: CursorParam = None,
) -> ExportJobList:
    """自己建立的 job，由新到舊。Admin 可看到所有人的。"""
    return await service.list_exports(runtime.db, user, event_id, limit=limit, cursor=cursor)


@router.get(
    "/{export_id}", summary="匯出 job 的狀態", responses=documented_errors(ErrorCode.NOT_FOUND)
)
@requires_login
async def get_export(
    event_id: ResourceId, export_id: ResourceId, user: CurrentUserDep, runtime: RuntimeDep
) -> ExportJob:
    """只限 job 的建立者與 Admin。執行中時每秒查詢一次即可得知進度。"""
    return await service.get_export(runtime.db, user, event_id, export_id)


@router.get(
    "/{export_id}/file",
    summary="下載 Excel 報表",
    response_class=StreamingResponse,
    responses={
        200: {"content": {XLSX: {"schema": {"type": "string", "format": "binary"}}}},
        **documented_errors(ErrorCode.NOT_FOUND, ErrorCode.JOB_NOT_READY, ErrorCode.EXPORT_EXPIRED),
    },
)
@requires_login
async def download_report(
    event_id: ResourceId, export_id: ResourceId, user: CurrentUserDep, runtime: RuntimeDep
) -> StreamingResponse:
    """只限 job 的建立者與 Admin，且目前仍有此活動的報表權限。完成後 24 小時內可下載。"""
    mark_file_transfer()
    report = await service.open_report(runtime.db, user, event_id, export_id)
    return StreamingResponse(
        report.chunks,
        media_type=XLSX,
        headers={
            # 傳到一半中斷時，瀏覽器才知道檔案不完整
            "Content-Length": str(report.size),
            "Content-Disposition": (
                f'attachment; filename="event-{event_id}-report-{export_id}.xlsx"'
            ),
        },
    )


@router.delete(
    "/{export_id}",
    summary="刪除匯出",
    status_code=204,
    responses=documented_errors(ErrorCode.NOT_FOUND),
)
@requires_login
async def delete_export(
    event_id: ResourceId, export_id: ResourceId, user: CurrentUserDep, runtime: RuntimeDep
) -> Response:
    """只限 job 的建立者與 Admin，且目前仍有此活動的報表權限。任何狀態都可刪除，包含執行中。"""
    await service.delete_export(runtime.db, user, event_id, export_id)
    runtime.logs.info("export_deleted", export_id=export_id, event_id=event_id)
    return Response(status_code=204)
