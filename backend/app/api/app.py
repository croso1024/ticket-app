"""組合 API 應用程式。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import docs, health
from app.api.authorization import SecuredRoute, ensure_routes_are_secured
from app.api.middleware import RequestContextMiddleware
from app.api.origin import OriginMiddleware
from app.api.responses import install_error_handlers
from app.core.config import ApiSettings
from app.modules.auth.router import router as auth_router
from app.modules.events.router import router as events_router
from app.modules.orders.router import admin_router as admin_orders_router
from app.modules.orders.router import router as orders_router
from app.modules.payments.router import router as payments_router
from app.modules.realtime.router import router as seats_router
from app.modules.realtime.seat_maps import SeatMaps
from app.modules.seat_import.router import router as imports_router
from app.runtime import capture_library_logs, create_runtime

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
            yield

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
        seats_router,
        imports_router,
        orders_router,
        admin_orders_router,
        payments_router,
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
        unlogged_paths=frozenset({f"{API_PREFIX}/health"}),
    )
    return app
