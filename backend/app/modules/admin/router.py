"""系統管理的端點，只開放 Admin。"""

from typing import Annotated

from fastapi import Query
from pydantic import Field, StringConstraints

from app.api.authorization import CurrentUserDep, create_router, requires
from app.api.dependencies import RuntimeDep
from app.api.pagination import CursorParam, LimitParam
from app.api.responses import documented_errors
from app.api.schemas import Line, ResourceId
from app.core.errors import ErrorCode
from app.modules.admin import logs, users
from app.modules.admin.models import LogList, ManagedUser, ManagedUserList, UpdateUserRequest
from app.modules.auth.roles import Role

router = create_router(prefix="/admin", tags=["系統管理"])

EmailKeyword = Annotated[Line, Field(min_length=1, max_length=254)]
# 與 X-Request-ID 接受的格式相同
RequestId = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9-]{1,64}$")
]


@router.get("/users", summary="使用者列表")
@requires(Role.ADMIN)
async def list_users(
    runtime: RuntimeDep,
    q: Annotated[EmailKeyword | None, Query(description="email 關鍵字，不分大小寫")] = None,
    role: Role | None = None,
    is_active: bool | None = None,
    limit: LimitParam = 20,
    cursor: CursorParam = None,
) -> ManagedUserList:
    """由新到舊。"""
    return await users.list_users(
        runtime.db, email_keyword=q, role=role, is_active=is_active, limit=limit, cursor=cursor
    )


@router.patch(
    "/users/{user_id}",
    summary="修改使用者的角色或狀態",
    responses=documented_errors(ErrorCode.CANNOT_MODIFY_SELF, ErrorCode.NOT_FOUND),
)
@requires(Role.ADMIN)
async def update_user(
    user_id: ResourceId, body: UpdateUserRequest, operator: CurrentUserDep, runtime: RuntimeDep
) -> ManagedUser:
    """只需提供要修改的欄位。有變更時，該使用者的所有登入憑證從下一個請求起失效。

    不可修改自己。兩位 Admin 同時停用或降級對方時，後處理的一方得到 `forbidden`。
    """
    user = await users.update_user(runtime.db, operator, user_id, body)
    runtime.logs.info(
        "user_updated", target_user_id=user.id, **body.model_dump(mode="json", exclude_unset=True)
    )
    return user


@router.get("/logs", summary="以請求編號查詢日誌")
@requires(Role.ADMIN)
async def list_logs(
    runtime: RuntimeDep,
    request_id: Annotated[RequestId, Query(description="錯誤訊息或 `X-Request-ID` 標頭的編號")],
    limit: LimitParam = 100,
    cursor: CursorParam = None,
) -> LogList:
    """由舊到新，包含由此請求引發的其他請求，例如金流回呼。

    日誌為批次寫入，剛結束的請求可能稍後才查得到。查無資料時回傳空的 `items`。
    """
    return await logs.list_logs(runtime.db, request_id=request_id, limit=limit, cursor=cursor)
