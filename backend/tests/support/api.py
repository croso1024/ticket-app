"""在測試程序內執行 API，連線到真正的資料庫。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
from fastapi import FastAPI

from app.api.app import create_app
from app.core.config import Settings
from app.runtime import Runtime

ALLOWED_ORIGIN = "http://localhost:8080"


@dataclass(frozen=True)
class RunningApi:
    app: FastAPI
    # 沒有登入的 client。路徑以 /api/v1 之後的部分表示，例如 "/health"
    client: httpx.AsyncClient

    @property
    def runtime(self) -> Runtime:
        return self.app.state.runtime

    def new_client(self) -> httpx.AsyncClient:
        """各自擁有獨立 cookie 的 client，代表不同的瀏覽器。"""
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(self.app), base_url="http://testserver/api/v1"
        )


def make_settings(database_url: str, **overrides) -> Settings:
    values = {
        "database_url": database_url,
        "allowed_origins": frozenset({ALLOWED_ORIGIN}),
        "db_pool_size": 10,
    }
    return Settings(**(values | overrides))


@asynccontextmanager
async def running_api(settings: Settings, app: FastAPI | None = None) -> AsyncIterator[RunningApi]:
    """啟動一個 API 副本。同時啟動兩個即可模擬多副本。"""
    app = app if app is not None else create_app(settings)
    async with app.router.lifespan_context(app):
        api = RunningApi(app, client=None)  # type: ignore[arg-type]
        async with api.new_client() as client:
            yield RunningApi(app, client)


def error_code(response: httpx.Response) -> str:
    """錯誤回應的 code，同時確認符合共同的格式。"""
    body = response.json()
    assert set(body) == {"error"}, body
    error = body["error"]
    assert set(error) == {"code", "message", "request_id", "details"}
    assert error["message"]
    assert error["request_id"] == response.headers["X-Request-ID"]
    return error["code"]
