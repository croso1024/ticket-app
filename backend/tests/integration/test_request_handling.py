"""request_id、存取日誌、共同的錯誤格式與健康檢查。"""

import asyncio
import json
import re

import pytest
from sqlalchemy import text

from app.api.app import create_app
from app.api.authorization import public
from tests.support.api import error_code, make_settings, running_api


async def test_health(api):
    response = await api.client.get("/health")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


async def test_health_reports_unreachable_database():
    # port 1 沒有服務，連線會立即被拒絕
    settings = make_settings("postgresql://user:password@127.0.0.1:1/ticket_test")
    async with running_api(settings) as api:
        response = await api.client.get("/health")
    assert (response.status_code, error_code(response)) == (503, "service_unavailable")


async def test_request_id_from_gateway_is_used(api):
    response = await api.client.get("/missing", headers={"X-Request-ID": "9f2c41d87b3e4a5f"})
    assert response.headers["X-Request-ID"] == "9f2c41d87b3e4a5f"
    assert response.json()["error"]["request_id"] == "9f2c41d87b3e4a5f"


@pytest.mark.parametrize("value", [None, "", "a" * 65, 'x"} injected', "a b"])
async def test_missing_or_malformed_request_id_is_replaced(api, value):
    headers = {} if value is None else {"X-Request-ID": value}
    response = await api.client.get("/missing", headers=headers)
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Request-ID"])


async def test_every_response_disables_caching(api):
    for path in ("/health", "/missing"):
        response = await api.client.get(path)
        assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize(
    ("method", "path", "status_code", "code"),
    [
        ("GET", "/missing", 404, "not_found"),
        ("GET", "/health/", 404, "not_found"),
        ("DELETE", "/health", 405, "method_not_allowed"),
    ],
)
async def test_framework_errors_use_the_common_format(api, method, path, status_code, code):
    response = await api.client.request(method, path)
    assert (response.status_code, error_code(response)) == (status_code, code)


async def test_access_log_is_saved(api, sql):
    await api.client.get("/missing?token=secret", headers={"X-Request-ID": "req-1"})
    await api.client.get("/health", headers={"X-Request-ID": "req-2"})
    await api.runtime.logs.flush()

    [row] = await sql.fetch("SELECT * FROM service_logs WHERE event = 'http_request'")
    assert (row["service"], row["level"], row["request_id"]) == ("api", "info", "req-1")
    assert row["instance_id"] == api.runtime.logs.instance_id
    payload = json.loads(row["payload"])
    assert payload.pop("duration_ms") >= 0
    # 查詢字串可能含有個人資料，不記錄
    assert payload == {
        "method": "GET",
        "path": "/api/v1/missing",
        "status_code": 404,
        "error_code": "not_found",
        "user_id": None,
    }


@pytest.fixture
async def failing_api(database_url):
    """帶有各種失敗端點的 API。"""
    settings = make_settings(database_url, db_pool_size=1, db_pool_timeout_seconds=0.1)
    app = create_app(settings)

    async def bug():
        raise RuntimeError("db-password")

    async def pool_exhausted():
        async with app.state.runtime.db.transaction(), app.state.runtime.db.transaction():
            pass

    async def connection_lost():
        async with app.state.runtime.db.transaction() as connection:
            await connection.execute(text("SELECT pg_terminate_backend(pg_backend_pid())"))

    async def sql_error():
        async with app.state.runtime.db.transaction() as connection:
            await connection.execute(text("SELECT 1 / 0"))

    for endpoint in (bug, pool_exhausted, connection_lost, sql_error):
        app.get(f"/api/v1/{endpoint.__name__}")(public("測試")(endpoint))
    async with running_api(settings, app) as api:
        yield api


@pytest.mark.parametrize(
    ("path", "error_type", "status_code", "code"),
    [
        ("/bug", "RuntimeError", 500, "internal_error"),
        ("/sql_error", "DataError", 500, "internal_error"),
        ("/pool_exhausted", "TimeoutError", 503, "service_unavailable"),
        ("/connection_lost", "OperationalError", 503, "service_unavailable"),
    ],
)
async def test_unexpected_errors(failing_api, sql, path, error_type, status_code, code):
    response = await failing_api.client.get(path, headers={"X-Request-ID": "req-1"})
    assert (response.status_code, error_code(response)) == (status_code, code)
    assert "db-password" not in response.text

    await failing_api.runtime.logs.flush()
    failure, access = await sql.fetch(
        "SELECT event, level, payload FROM service_logs WHERE request_id = 'req-1' ORDER BY id"
    )
    # 核對例外類型，避免測試端點本身寫錯時也剛好得到 500
    assert json.loads(failure["payload"])["error_type"] == error_type
    expected_event = "unhandled_exception" if status_code == 500 else "database_unavailable"
    assert (failure["event"], failure["level"]) == (expected_event, "error")
    assert (access["event"], access["level"]) == ("http_request", "error")


async def test_connections_closed_by_the_database_are_replaced(api, sql):
    """資料庫重啟後，連線池內已關閉的連線不應造成下一個請求失敗。"""
    db = api.runtime.db

    async def hold():
        async with db.transaction() as connection:
            await connection.execute(text("SELECT pg_sleep(0.05)"))

    await asyncio.gather(*(hold() for _ in range(5)))
    terminated = await sql.fetchval(
        """
        SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity
        WHERE application_name = 'api' AND datname = current_database()
        """
    )
    assert terminated >= 5
    await asyncio.sleep(0.05)
    responses = await asyncio.gather(*(api.client.get("/health") for _ in range(5)))
    assert [response.status_code for response in responses] == [200] * 5
