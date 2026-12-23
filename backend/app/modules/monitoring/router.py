"""監控的端點，只開放 Admin（M1）。"""

from typing import Annotated

from fastapi import Depends, Query, Request

from app.api.authorization import create_router, requires
from app.api.pagination import CursorParam, LimitParam
from app.core.database import Database
from app.modules.auth.roles import Role
from app.modules.monitoring import alerts
from app.modules.monitoring.metrics import MAX_WINDOW_SECONDS, MetricsReader
from app.modules.monitoring.models import AlertList, AlertStatus, MetricList

router = create_router(prefix="/admin", tags=["監控"])


async def _get_metrics_reader(request: Request) -> MetricsReader:
    return request.app.state.metrics_reader


async def _get_monitoring_db(request: Request) -> Database:
    return request.app.state.monitoring_db


MetricsReaderDep = Annotated[MetricsReader, Depends(_get_metrics_reader)]
MonitoringDbDep = Annotated[Database, Depends(_get_monitoring_db)]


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


@router.get("/alerts", summary="告警列表")
@requires(Role.ADMIN)
async def list_alerts(
    db: MonitoringDbDep,
    status: Annotated[AlertStatus | None, Query(description="只列出進行中或已結束的告警")] = None,
    limit: LimitParam = 20,
    cursor: CursorParam = None,
) -> AlertList:
    """由新到舊。同一規則與對象最多一筆進行中的告警。"""
    return await alerts.list_alerts(db, status=status, limit=limit, cursor=cursor)
