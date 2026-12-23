"""組合 API 應用程式。"""

import asyncio
import signal
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import docs, health
from app.api.authorization import SecuredRoute, ensure_routes_are_secured
from app.api.middleware import RequestContextMiddleware
from app.api.origin import OriginMiddleware
from app.api.responses import install_error_handlers
from app.core.config import ApiSettings
from app.core.database import Database, describe_unavailable, is_database_unavailable
from app.modules.admin.router import router as admin_router
from app.modules.auth.router import router as auth_router
from app.modules.events.router import admin_router as admin_events_router
from app.modules.events.router import router as events_router
from app.modules.monitoring.alerts import AlertChecker
from app.modules.monitoring.metrics import MetricsReader
from app.modules.monitoring.router import router as monitoring_router
from app.modules.monitoring.writer import MetricsWriter
from app.modules.orders.router import admin_router as admin_orders_router
from app.modules.orders.router import router as orders_router
from app.modules.payments.router import router as payments_router
from app.modules.realtime.hub import SeatEventHub
from app.modules.realtime.router import router as seats_router
from app.modules.realtime.seat_maps import SeatMaps
from app.modules.reports.router import router as exports_router
from app.modules.seat_import.router import router as imports_router
from app.runtime import Runtime, capture_library_logs, create_runtime
from app.worker.runner import WorkerTask, run_tasks

API_PREFIX = "/api/v1"


def create_app(settings: ApiSettings, *, capture_logs: bool = False) -> FastAPI:
    """`capture_logs` 會改變整個程序的 logging 設定，只由正式的啟動點開啟。"""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # 再檢查一次，涵蓋建立應用程式之後才加入的路由
        ensure_routes_are_secured(app)
        async with create_runtime(settings, "api") as runtime:
            if capture_logs:
                capture_library_logs(runtime.logs)
            app.state.runtime = runtime
            app.state.seat_maps = SeatMaps(runtime.db)
            # 專用的一條連線。與其他請求共用連線池時，搶票的尖峰會讓座位圖停止更新
            realtime_db = Database(
                settings.database_url.get_secret_value(),
                application_name="api-realtime",
                pool_size=1,
            )
            hub = app.state.seat_event_hub = SeatEventHub(realtime_db, settings)
            # 同樣是專用的一條連線。滿載時最需要指標與告警，不可與搶票共用連線池
            monitoring_db = Database(
                settings.database_url.get_secret_value(),
                application_name="api-monitoring",
                pool_size=1,
            )
            app.state.monitoring_db = monitoring_db
            app.state.metrics_reader = MetricsReader(monitoring_db, settings)
            metrics_writer = MetricsWriter(
                monitoring_db,
                runtime.metrics,
                instance_id=runtime.logs.instance_id,
                count_connections=lambda: hub.connection_count,
            )
            tasks = [
                *hub.tasks(),
                *metrics_writer.tasks(),
                *AlertChecker(monitoring_db, settings).tasks(),
            ]
            try:
                async with _running_in_background(runtime, tasks):
                    yield
                await _write_remaining_metrics(runtime, metrics_writer)
            finally:
                await realtime_db.close()
                await monitoring_db.close()

    app = FastAPI(
        title="搶票平台 API",
        lifespan=lifespan,
        # 結尾多了斜線時回覆 404，不轉址
        redirect_slashes=False,
        # 文件由 app/api/docs.py 提供
        openapi_url=None,
    )
    # 直接在 app 上註冊的端點也必須宣告授權規則
    app.router.route_class = SecuredRoute
    install_error_handlers(app)
    docs.install_openapi(app)
    for router in (
        auth_router,
        events_router,
        admin_events_router,
        seats_router,
        imports_router,
        orders_router,
        admin_orders_router,
        payments_router,
        exports_router,
        monitoring_router,
        admin_router,
        health.router,
        docs.router,
    ):
        app.include_router(router, prefix=API_PREFIX)
    ensure_routes_are_secured(app)
    # 後加入的在外層。Origin 被拒絕的請求也要有 request_id 與存取日誌
    app.add_middleware(OriginMiddleware, allowed_origins=settings.allowed_origins)
    app.add_middleware(
        RequestContextMiddleware,
        get_logs=lambda: app.state.runtime.logs,
        get_metrics=lambda: app.state.runtime.metrics,
        unlogged_paths=frozenset({f"{API_PREFIX}/health"}),
    )
    return app


async def _write_remaining_metrics(runtime: Runtime, writer: MetricsWriter) -> None:
    try:
        await writer.write_remaining()
    except Exception as error:
        # 停止時可遺失最後一批（M5），但其他錯誤不可掩蓋
        if not is_database_unavailable(error):
            raise
        runtime.logs.error("database_unavailable", error_type=describe_unavailable(error))


@asynccontextmanager
async def _running_in_background(
    runtime: Runtime, tasks: Sequence[WorkerTask]
) -> AsyncIterator[None]:
    """服務期間持續執行 `tasks`。單次失敗會自行重試；迴圈意外結束時停止整個程序，由 Docker 重啟。"""
    stop = asyncio.Event()
    is_stopping = False

    def stop_process(_: asyncio.Task[None]) -> None:
        if not is_stopping:
            signal.raise_signal(signal.SIGTERM)

    running = asyncio.create_task(run_tasks(runtime, tasks, stop))
    running.add_done_callback(stop_process)
    try:
        yield
    finally:
        is_stopping = True
        stop.set()
        await running
