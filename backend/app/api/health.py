"""健康檢查，供 Docker 使用。"""

import asyncio
from typing import Literal

from pydantic import BaseModel

from app.api.authorization import create_router, public
from app.api.dependencies import RuntimeDep
from app.api.responses import documented_errors
from app.core.database import is_database_unavailable
from app.core.errors import AppError, ErrorCode

DATABASE_TIMEOUT_SECONDS = 2.0

router = create_router(tags=["系統"])


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


@router.get(
    "/health",
    summary="健康檢查",
    responses=documented_errors(ErrorCode.SERVICE_UNAVAILABLE),
)
@public("只回傳是否正常，不透露版本或內部資訊")
async def get_health(runtime: RuntimeDep) -> HealthResponse:
    try:
        async with asyncio.timeout(DATABASE_TIMEOUT_SECONDS):
            await runtime.db.ping()
    except TimeoutError as error:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE) from error
    except Exception as error:
        # 每隔數秒就會呼叫一次，因此不記錄日誌，只回覆狀態
        if is_database_unavailable(error):
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE) from error
        raise
    return HealthResponse()
