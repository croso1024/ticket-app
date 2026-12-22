"""對 compose.test.yaml 啟動的整組服務進行測試：Gateway、兩個 API 副本與金流服務。

只有在 Docker 內以 README.md 的指令執行時才有這些服務，否則略過。
"""

import asyncio
import json
import os
import re

import asyncpg
import httpx
import pytest

from app.core.context import RequestContext, bind_context
from app.runtime import create_runtime
from app.worker.runner import WorkerTask, run_tasks
from tests.support.api import error_code, make_settings

GATEWAY_URL = os.environ.get("STACK_GATEWAY_URL")

pytestmark = pytest.mark.skipif(not GATEWAY_URL, reason="需要 compose.test.yaml 啟動的服務")


@pytest.fixture
async def gateway():
    async with httpx.AsyncClient(base_url=GATEWAY_URL, trust_env=False) as client:
        yield client


@pytest.fixture
async def stack_sql():
    connection = await asyncpg.connect(os.environ["STACK_DATABASE_URL"])
    yield connection
    await connection.close()


async def find_logs(connection, request_id: str, services: set[str]) -> list[asyncpg.Record]:
    """日誌為批次寫入，因此等到所有服務都出現為止。"""
    rows = []
    for _ in range(50):
        rows = await connection.fetch(
            "SELECT * FROM service_logs WHERE request_id = $1 ORDER BY logged_at", request_id
        )
        if services <= {row["service"] for row in rows}:
            return rows
        await asyncio.sleep(0.1)
    raise AssertionError(f"只找到 {[(row['service'], row['event']) for row in rows]}")


async def test_request_id_is_generated_by_the_gateway(gateway, stack_sql):
    response = await gateway.get("/api/v1/missing", headers={"X-Request-ID": "from-client"})
    request_id = response.headers["X-Request-ID"]
    assert re.fullmatch(r"[0-9a-f]{32}", request_id)
    # 標頭、錯誤內容與日誌必須是同一個編號
    assert error_code(response) == "not_found"
    [row] = await find_logs(stack_sql, request_id, {"api"})
    assert row["event"] == "http_request"


async def test_request_id_reaches_api_worker_and_payment_service(gateway, stack_sql):
    """一個請求經過 API，再由 worker 以相同編號呼叫金流服務，三者都能以此編號查到日誌。"""
    response = await gateway.get("/api/v1/missing")
    request_id = response.headers["X-Request-ID"]

    settings = make_settings(
        os.environ["STACK_DATABASE_URL"],
        payment_service_url=os.environ["STACK_PAYMENT_SERVICE_URL"],
    )
    stop = asyncio.Event()
    results = {}

    async def call_payment_service(runtime) -> bool:
        with bind_context(RequestContext(request_id=request_id)):
            await runtime.payments.create_payment(
                payment_id=9001, amount=10080, request_id=request_id
            )
            for payment_id in (16, 9001):
                results[payment_id] = await runtime.payments.get_result(
                    payment_id=payment_id, request_id=request_id
                )
            await runtime.payments.refund(payment_id=9001, request_id=request_id)
            runtime.logs.info("payment_checked")
        stop.set()
        return False

    async with create_runtime(settings, "worker") as runtime:
        await run_tasks(runtime, [WorkerTask("payment", 60, call_payment_service)], stop)

    # DESIGN.md「模擬金流」的測試向量
    assert results == {16: "failed", 9001: "succeeded"}
    rows = await find_logs(stack_sql, request_id, {"api", "worker", "payment"})
    events = {(row["service"], row["event"]) for row in rows}
    assert events >= {
        ("api", "http_request"),
        ("worker", "payment_checked"),
        ("payment", "payment_accepted"),
        ("payment", "payment_queried"),
        ("payment", "refund_completed"),
    }


async def test_requests_are_distributed_to_both_replicas(gateway, stack_sql):
    responses = await asyncio.gather(*(gateway.get("/api/v1/missing") for _ in range(20)))
    ids = [response.headers["X-Request-ID"] for response in responses]
    assert len(set(ids)) == 20
    for request_id in ids:
        await find_logs(stack_sql, request_id, {"api"})
    replicas = await stack_sql.fetchval(
        "SELECT count(DISTINCT instance_id) FROM service_logs WHERE request_id = ANY($1)", ids
    )
    assert replicas == 2


@pytest.mark.parametrize("role", ["admin", "user", "viewer"])
async def test_test_accounts_can_log_in(gateway, role):
    """帳號由初始化程序建立。"""
    credentials = {
        "email": f"{role}@example.com",
        "password": os.environ[f"TEST_{role.upper()}_PASSWORD"],
    }
    response = await gateway.post("/api/v1/auth/login", json=credentials)
    assert (response.status_code, response.json()["role"]) == (200, role)


async def test_logout_applies_to_every_replica(gateway):
    """登出後，不論請求分到哪個副本都立即失效。"""
    credentials = {"email": "user@example.com", "password": os.environ["TEST_USER_PASSWORD"]}
    response = await gateway.post("/api/v1/auth/login", json=credentials)
    assert (response.status_code, response.json()["role"]) == (200, "user")
    session = {"Cookie": f"session={gateway.cookies['session']}"}

    async def statuses() -> set[int]:
        async with httpx.AsyncClient(base_url=GATEWAY_URL, trust_env=False) as client:
            responses = await asyncio.gather(
                *(client.get("/api/v1/auth/me", headers=session) for _ in range(10))
            )
        return {response.status_code for response in responses}

    assert await statuses() == {200}
    assert (await gateway.post("/api/v1/auth/logout")).status_code == 204
    assert await statuses() == {401}


async def test_gateway_errors_use_the_common_format(gateway):
    too_large = await gateway.post("/api/v1/missing", content=b"x" * (2 * 1024 * 1024))
    assert (too_large.status_code, error_code(too_large)) == (413, "file_too_large")
    # /api/v1 少了結尾的斜線時，不可由 Nginx 轉址
    for path in ("/no-such-page", "/api/v1", "/api/v1/no-such-endpoint"):
        unknown = await gateway.get(path)
        assert (unknown.status_code, error_code(unknown)) == (404, "not_found")
        # 不可由 API 與 Gateway 重複加上
        assert unknown.headers.get_list("Cache-Control") == ["no-store"]


@pytest.mark.parametrize(
    "request_head",
    [
        b"GET /%zz HTTP/1.1\r\nHost: gateway",
        b"GET / HTTP/3.0\r\nHost: gateway",
        b"POST /api/v1/auth/login HTTP/1.1\r\nHost: gateway\r\nTransfer-Encoding: unknown",
    ],
    ids=["path", "version", "transfer-encoding"],
)
async def test_malformed_request_uses_the_common_format(request_head):
    host = httpx.URL(GATEWAY_URL).host
    reader, writer = await asyncio.open_connection(host, 80)
    writer.write(request_head + b"\r\n\r\n")
    await writer.drain()
    head, _, body = (await reader.read()).partition(b"\r\n\r\n")
    writer.close()
    assert head.startswith(b"HTTP/1.1 400 ")
    assert json.loads(body)["error"]["code"] == "bad_request"
