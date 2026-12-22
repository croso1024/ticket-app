"""request_id、存取日誌、共同的錯誤格式與健康檢查。"""

import asyncio
import inspect
import json
import re

import pytest
from fastapi import Request
from sqlalchemy import text

from app.api.app import create_app
from app.api.authorization import public, registered_routes
from app.api.responses import parse_body
from app.api.schemas import RequestBody, StrictInteger
from app.core.errors import AppError, ErrorCode
from tests.support.accounts import sign_in
from tests.support.api import error_code, make_settings, running_api
from tests.support.events import event_request


async def test_health(api):
    response = await api.client.get("/health")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


async def test_health_reports_unreachable_database():
    # port 1 沒有服務，連線會立即被拒絕
    settings = make_settings("postgresql://user:password@127.0.0.1:1/ticket_test")
    async with running_api(settings) as api:
        response = await api.client.get("/health")
    assert (response.status_code, error_code(response)) == (503, "service_unavailable")


async def test_health_does_not_wait_for_a_stuck_database(api, monkeypatch):
    async def stuck():
        await asyncio.Event().wait()

    monkeypatch.setattr(api.runtime.db, "ping", stuck)
    monkeypatch.setattr("app.api.health.DATABASE_TIMEOUT_SECONDS", 0.05)
    async with asyncio.timeout(2):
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


def test_nothing_runs_in_the_thread_pool():
    """一般函式的端點與 dependency 會交給 thread pool，每個請求都多一次切換，尖峰時還會排隊。"""

    def calls(dependant):
        yield dependant.call
        for inner in dependant.dependencies:
            yield from calls(inner)

    app = create_app(make_settings("postgresql://unused@localhost/unused"))
    found = {call for item in registered_routes(app) for call in calls(item.route.dependant)}
    assert len(found) > 5
    assert [call for call in found if not inspect.iscoroutinefunction(call)] == []


async def test_openapi_describes_the_actual_error_format(api):
    schema = (await api.client.get("/openapi.json")).json()
    assert "HTTPValidationError" not in json.dumps(schema)
    expected = {"$ref": "#/components/schemas/ErrorResponse"}
    assert "ErrorResponse" in schema["components"]["schemas"]

    def error_statuses(method: str, path: str) -> set[str]:
        responses = schema["paths"][f"/api/v1{path}"][method]["responses"]
        errors = {status: item for status, item in responses.items() if status >= "400"}
        for item in errors.values():
            assert item["content"]["application/json"]["schema"] == expected
        return set(errors)

    assert error_statuses("post", "/auth/login") == {"401", "403", "422"}
    assert error_statuses("get", "/auth/me") == {"401"}
    assert error_statuses("post", "/events") == {"401", "403", "422"}
    assert error_statuses("post", "/events/{event_id}/publish") == {
        "401", "403", "404", "409", "422",
    }  # fmt: skip


async def test_error_response_can_include_headers(database_url):
    settings = make_settings(database_url)
    app = create_app(settings)

    @app.get("/api/v1/replayed")
    @public("測試")
    async def replayed():
        raise AppError(ErrorCode.EVENT_HAS_NO_SEATS, headers={"Idempotency-Replayed": "true"})

    async with running_api(settings, app) as api:
        response = await api.client.get("/replayed")
    assert (response.status_code, error_code(response)) == (409, "event_has_no_seats")
    assert response.headers["Idempotency-Replayed"] == "true"


@pytest.mark.parametrize(
    ("content", "field"),
    [
        (b'{"amount": "1"}', "amount"),
        (b"{}", "amount"),
        (b'{"amount": 1, "unknown": 1}', "unknown"),
        (b"{", "body"),
        (b"", "body"),
        (b"[]", "body"),
        (b"\xff", "body"),
    ],
)
async def test_body_parsed_by_the_endpoint_uses_the_same_error_format(database_url, content, field):
    """例如金流回呼必須先以原始內容驗證簽章，之後才能解析。"""

    class Callback(RequestBody):
        amount: StrictInteger

    settings = make_settings(database_url)
    app = create_app(settings)

    @app.post("/api/v1/callback")
    @public("測試")
    async def callback(request: Request):
        return {"amount": parse_body(Callback, await request.body()).amount}

    async with running_api(settings, app) as api:
        response = await api.client.post("/callback", content=content)
        assert (response.status_code, error_code(response)) == (422, "validation_failed")
        [problem] = response.json()["error"]["details"]["fields"]
        assert problem["field"] == field
        accepted = await api.client.post("/callback", content=b'{"amount": 1}')
        assert accepted.json() == {"amount": 1}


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

    # 與資料庫無關的逾時與連線錯誤，不可視為資料庫無法使用
    async def unrelated_timeout():
        async with asyncio.timeout(0.01):
            await asyncio.sleep(60)

    async def unrelated_connection_error():
        async with app.state.runtime.db.transaction():
            raise ConnectionResetError

    async def sql_error():
        async with app.state.runtime.db.transaction() as connection:
            await connection.execute(text("SELECT 1 / 0"))

    # traceback 包含程式碼的內容，因此值不可直接寫在會失敗的那一行
    secrets = {"email": "secret@example.com", "hash": "secret-hash", "value": "secret-value"}

    async def constraint_violated():
        async with app.state.runtime.db.transaction() as connection:
            await connection.execute(
                text("INSERT INTO users (email, password_hash, role) VALUES (:e, :p, 'x')"),
                {"e": secrets["email"], "p": secrets["hash"]},
            )

    async def wrong_parameter_type():
        async with app.state.runtime.db.transaction() as connection:
            await connection.execute(
                text("SELECT id FROM users WHERE id = :id"), {"id": secrets["value"]}
            )

    for endpoint in (
        bug,
        pool_exhausted,
        connection_lost,
        unrelated_timeout,
        unrelated_connection_error,
        sql_error,
        constraint_violated,
        wrong_parameter_type,
    ):
        app.get(f"/api/v1/{endpoint.__name__}")(public("測試")(endpoint))
    async with running_api(settings, app) as api:
        yield api


@pytest.mark.parametrize(
    ("path", "error_type", "status_code", "code"),
    [
        ("/bug", "RuntimeError", 500, "internal_error"),
        ("/sql_error", "DataError", 500, "internal_error"),
        ("/unrelated_timeout", "TimeoutError", 500, "internal_error"),
        ("/unrelated_connection_error", "ConnectionResetError", 500, "internal_error"),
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


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/constraint_violated", "[23514] new row for relation"),
        ("/wrong_parameter_type", "DataError"),
    ],
)
async def test_database_errors_are_logged_without_data(failing_api, sql, path, expected):
    """PostgreSQL 的 DETAIL 會列出整列資料，包含密碼雜湊；asyncpg 的錯誤則包含參數的值。"""
    response = await failing_api.client.get(path)
    assert (response.status_code, error_code(response)) == (500, "internal_error")
    await failing_api.runtime.logs.flush()
    saved = await sql.fetchval("SELECT string_agg(service_logs::text, '') FROM service_logs")
    # 仍須保留足以找出原因的資訊
    assert expected in saved
    assert "test_request_handling.py" in saved
    assert "secret@" not in saved
    assert "secret-" not in saved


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


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"title": "  "}, "至少需要 1 個字元"),
        ({"title": "a" * 201}, "最多 200 個字元"),
        ({"description": "a" * 5001}, "最多 5000 個字元"),
        ({"zones": [{"zone_code": "", "price": 1}]}, "至少需要 1 個字元"),
        ({"zones": [{"zone_code": "a" * 21, "price": 1}]}, "最多 20 個字元"),
        ({"zones": []}, "至少需要 1 項"),
        ({"zones": [{"zone_code": f"{n}", "price": 1} for n in range(101)]}, "最多 100 項"),
    ],
)
async def test_length_errors_distinguish_text_from_lists(api, change, message):
    account = await sign_in(api)
    response = await account.client.post("/events", json=event_request(**change))
    assert (response.status_code, error_code(response)) == (422, "validation_failed")
    [problem] = response.json()["error"]["details"]["fields"]
    assert problem["message"] == message
