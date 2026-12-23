"""座位匯入的端點。"""

from fastapi import Request, Response
from fastapi.responses import StreamingResponse

from app.api.authorization import CurrentUserDep, create_router, requires
from app.api.dependencies import RuntimeDep
from app.api.pagination import CursorParam, LimitParam
from app.api.responses import documented_errors
from app.api.schemas import ResourceId
from app.core.context import mark_file_transfer
from app.core.errors import ErrorCode
from app.modules.auth.roles import Role
from app.modules.seat_import import service
from app.modules.seat_import.models import ImportJob, ImportJobList
from app.modules.seat_import.uploads import UPLOAD_DOCUMENTATION, receive_upload

router = create_router(prefix="/events/{event_id}/imports", tags=["座位匯入"])


@router.post(
    "",
    summary="上傳座位檔案並建立匯入 job",
    status_code=202,
    responses={
        200: {"model": ImportJob, "description": "相同檔案的既有 job"},
        **documented_errors(
            ErrorCode.BAD_REQUEST,
            ErrorCode.NOT_FOUND,
            ErrorCode.EVENT_ALREADY_PUBLISHED,
            ErrorCode.IMPORT_IN_PROGRESS,
            ErrorCode.FILE_TOO_LARGE,
            ErrorCode.TOO_MANY_UPLOADS,
        ),
    },
    openapi_extra=UPLOAD_DOCUMENTATION,
)
@requires(Role.ADMIN, Role.USER)
async def create_import(
    event_id: ResourceId,
    request: Request,
    response: Response,
    user: CurrentUserDep,
    runtime: RuntimeDep,
) -> ImportJob:
    """只限活動的建立者與 Admin。檔案由背景工作處理，請以回傳的 `id` 查詢進度。

    上傳相同的檔案時回覆 200 與既有的 job，不會重複匯入。
    """
    mark_file_transfer()
    # 接收檔案可能需要很久，期間不可持有資料庫連線
    async with receive_upload(request) as upload:
        job, is_new = await service.create_import(runtime.db, user, event_id, upload)
    if is_new:
        runtime.logs.info("import_created", import_id=job.id, event_id=event_id, mode=job.mode)
    else:
        response.status_code = 200
    return job


@router.get("", summary="活動的匯入 job", responses=documented_errors(ErrorCode.NOT_FOUND))
@requires(Role.ADMIN, Role.USER)
async def list_imports(
    event_id: ResourceId,
    user: CurrentUserDep,
    runtime: RuntimeDep,
    limit: LimitParam = 20,
    cursor: CursorParam = None,
) -> ImportJobList:
    """由新到舊，不含 `errors`。只限活動的建立者與 Admin。"""
    return await service.list_imports(runtime.db, user, event_id, limit=limit, cursor=cursor)


@router.get(
    "/{import_id}",
    summary="匯入 job 的狀態與前 100 筆錯誤",
    responses=documented_errors(ErrorCode.NOT_FOUND),
)
@requires(Role.ADMIN, Role.USER)
async def get_import(
    event_id: ResourceId, import_id: ResourceId, user: CurrentUserDep, runtime: RuntimeDep
) -> ImportJob:
    """只限活動的建立者與 Admin。執行中時每秒查詢一次即可得知進度。"""
    return await service.get_import(runtime.db, user, event_id, import_id)


@router.get(
    "/{import_id}/errors.csv",
    summary="下載完整的錯誤報告",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"text/csv": {"schema": {"type": "string"}}}},
        **documented_errors(ErrorCode.NOT_FOUND, ErrorCode.JOB_NOT_READY),
    },
)
@requires(Role.ADMIN, Role.USER)
async def download_errors(
    event_id: ResourceId, import_id: ResourceId, user: CurrentUserDep, runtime: RuntimeDep
) -> StreamingResponse:
    """job 成功或失敗後皆可下載，沒有錯誤時只有標題列。只限活動的建立者與 Admin。"""
    mark_file_transfer()
    report = await service.open_error_report(runtime.db, user, event_id, import_id)
    return StreamingResponse(
        report,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="import-{import_id}-errors.csv"'},
    )
