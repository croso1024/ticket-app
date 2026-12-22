"""組合 API 應用程式。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import health
from app.api.middleware import RequestContextMiddleware
from app.api.responses import install_error_handlers
from app.core.config import Settings
from app.runtime import capture_library_logs, create_runtime

API_PREFIX = "/api/v1"


def create_app(settings: Settings, *, capture_logs: bool = False) -> FastAPI:
    """`capture_logs` 會改變整個程序的 logging 設定，只由正式的啟動點開啟。"""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with create_runtime(settings, "api") as runtime:
            if capture_logs:
                capture_library_logs(runtime.logs)
            app.state.runtime = runtime
            yield

    app = FastAPI(
        title="搶票平台 API",
        lifespan=lifespan,
        # 結尾多了斜線時回覆 404，不轉址
        redirect_slashes=False,
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
        openapi_url=f"{API_PREFIX}/openapi.json",
    )
    install_error_handlers(app)
    app.include_router(health.router, prefix=API_PREFIX)
    app.add_middleware(
        RequestContextMiddleware,
        get_logs=lambda: app.state.runtime.logs,
        unlogged_paths=frozenset({f"{API_PREFIX}/health"}),
    )
    return app
