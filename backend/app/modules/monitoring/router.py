"""監控的端點，只開放 Admin（M1）。"""

from typing import Annotated

from fastapi import Depends, Query, Request

from app.api.authorization import create_router, requires
from app.modules.auth.roles import Role
from app.modules.monitoring.metrics import MAX_WINDOW_SECONDS, MetricsReader
from app.modules.monitoring.models import MetricList

router = create_router(prefix="/admin", tags=["監控"])


async def _get_metrics_reader(request: Request) -> MetricsReader:
    return request.app.state.metrics_reader


MetricsReaderDep = Annotated[MetricsReader, Depends(_get_metrics_reader)]


@router.get("/metrics", summary="每秒系統指標")
@requires(Role.ADMIN)
async def list_metrics(
    reader: MetricsReaderDep,
    window_seconds: Annotated[
        int, Query(ge=1, le=MAX_WINDOW_SECONDS, description="最近多少秒")
    ] = 300,
) -> MetricList:
    """已合併所有 API 副本，每秒一筆，由舊到新。固定回傳整個區間，沒有資料的秒數為 null。

    最近的兩秒可能還有副本尚未寫入，因此不包含在內。
    """
    return await reader.list_seconds(window_seconds)
