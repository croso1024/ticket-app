"""經由真正的 Gateway 上傳，並由 worker-batch 執行（compose.test.yaml 啟動的服務）。"""

import asyncio
import os
import uuid
from pathlib import Path

import asyncpg
import httpx
import pytest

from app.modules.seat_import.uploads import MAX_FILE_BYTES
from tests.support.api import error_code
from tests.support.events import event_request
from tests.support.imports import HEADER
from tests.support.waiting import wait_until_equal

GATEWAY_URL = os.environ.get("STACK_GATEWAY_URL")
SAMPLES = Path(__file__).parents[3] / "sample-data"
MEGABYTE = 1024 * 1024
ZONES = [{"zone_code": code, "price": 1000} for code in "ABCD"]

pytestmark = pytest.mark.skipif(not GATEWAY_URL, reason="需要 compose.test.yaml 啟動的服務")


@pytest.fixture
async def stack_sql():
    connection = await asyncpg.connect(os.environ["STACK_DATABASE_URL"])
    yield connection
    await connection.close()


@pytest.fixture
async def owner():
    credentials = {"email": "user@example.com", "password": os.environ["TEST_USER_PASSWORD"]}
    async with httpx.AsyncClient(
        base_url=f"{GATEWAY_URL}/api/v1", trust_env=False, timeout=30
    ) as client:
        assert (await client.post("/auth/login", json=credentials)).status_code == 200
        yield client


async def create_event(owner: httpx.AsyncClient) -> str:
    response = await owner.post("/events", json=event_request(zones=ZONES))
    assert response.status_code == 201
    return f"/events/{response.json()['id']}"


class SlowUpload:
    """以原始的連線分段上傳，才能得知收到回應時已送出多少。"""

    def __init__(self, path: str, size: int, cookie: str = "") -> None:
        self._head = (
            f"POST /api/v1{path} HTTP/1.1\r\nHost: gateway\r\nContent-Length: {size}\r\n"
            f"Cookie: {cookie}\r\nContent-Type: multipart/form-data; boundary=b\r\n\r\n"
            '--b\r\nContent-Disposition: form-data; name="file"; filename="a.csv"\r\n\r\n'
        ).encode()

    async def __aenter__(self) -> "SlowUpload":
        self.reader, self.writer = await asyncio.open_connection(httpx.URL(GATEWAY_URL).host, 80)
        self.writer.write(self._head)
        return self

    async def __aexit__(self, *_: object) -> None:
        self.writer.close()

    async def send_until_answered(self, limit: int) -> tuple[bytes, int]:
        """每次送出 64KB，直到收到回應。回傳狀態列與已送出的大小。"""
        answer = asyncio.create_task(self.reader.readline())
        sent = 0
        while not answer.done() and sent < limit:
            self.writer.write(b"x" * 65536)
            await self.writer.drain()
            sent += 65536
            await asyncio.sleep(0.005)
        async with asyncio.timeout(10):
            return await answer, sent


async def test_unauthenticated_upload_is_rejected_before_it_is_received():
    async with SlowUpload("/events/1/imports", 20 * MEGABYTE) as upload:
        status, sent = await upload.send_until_answered(20 * MEGABYTE)
    assert status.startswith(b"HTTP/1.1 401 ")
    # Gateway 先收完內容才轉送時為 20MB
    assert sent < 5 * MEGABYTE

    # 提早回應後，Gateway 不可重用內容還沒傳完的連線
    async with httpx.AsyncClient(base_url=GATEWAY_URL, trust_env=False) as client:
        responses = await asyncio.gather(*(client.get("/api/v1/health") for _ in range(40)))
    assert {response.status_code for response in responses} == {200}


async def test_interrupted_upload_is_not_a_system_error(owner, stack_sql):
    """M2：使用者取消上傳不計入系統錯誤率。"""
    # 不存在的活動，只用來辨識日誌
    path = f"/events/{uuid.uuid4().int >> 80}/imports"
    cookie = f"session={owner.cookies['session']}"
    async with SlowUpload(path, 20 * MEGABYTE, cookie) as upload:
        upload.writer.write(b"x" * MEGABYTE)
        await upload.writer.drain()
        await asyncio.sleep(0.2)

    async def logged() -> list[tuple[str, str]]:
        rows = await stack_sql.fetch(
            """
            SELECT event, level FROM service_logs WHERE request_id IN (
                SELECT request_id FROM service_logs
                WHERE event = 'http_request' AND payload ->> 'path' = $1
            ) ORDER BY logged_at
            """,
            f"/api/v1{path}",
        )
        return [tuple(row) for row in rows]

    await wait_until_equal(logged, [("client_disconnected", "info"), ("http_request", "info")])


async def test_size_limits(owner):
    """20～21MB 由 API 拒絕並附上上限，更大的由 Gateway 拒絕。其他路徑仍為 1MB。"""
    event = await create_event(owner)

    async def upload(size: int) -> httpx.Response:
        return await owner.post(f"{event}/imports", files={"file": ("a.csv", b"x" * size)})

    response = await upload(MAX_FILE_BYTES + 1)
    assert (response.status_code, error_code(response)) == (413, "file_too_large")
    assert response.json()["error"]["details"] == {"max_bytes": MAX_FILE_BYTES}

    response = await upload(22 * MEGABYTE)
    assert (response.status_code, error_code(response)) == (413, "file_too_large")
    assert response.json()["error"]["details"] == {}

    response = await owner.post("/events", content=b"x" * (2 * MEGABYTE))
    assert response.status_code == 413


async def import_sample(owner: httpx.AsyncClient, event: str, name: str, mode: str) -> dict:
    response = await owner.post(
        f"{event}/imports",
        files={"file": (name, (SAMPLES / name).read_bytes())},
        data={"mode": mode},
    )
    assert response.status_code == 202, response.text
    path = f"{event}/imports/{response.json()['id']}"

    async def is_finished() -> bool:
        return (await owner.get(path)).json()["finished_at"] is not None

    await wait_until_equal(is_finished, True, limit_seconds=60)
    return (await owner.get(path)).json()


async def test_samples_are_imported_by_the_batch_worker(owner, stack_sql):
    event = await create_event(owner)
    for name in ("seats.csv", "seats.json"):
        job = await import_sample(owner, event, name, "all_or_nothing")
        assert (job["status"], job["imported_count"]) == ("succeeded", 200)
    job = await import_sample(owner, event, "seats-with-errors.csv", "skip_invalid")
    assert (job["status"], job["imported_count"], job["error_count"]) == ("succeeded", 3, 7)
    report = await owner.get(f"{event}/imports/{job['id']}/errors.csv")
    reasons = [line.split(",")[1] for line in report.text.splitlines()[1:]]
    assert set(reasons) == {
        "missing_field", "invalid_value", "unknown_zone", "duplicate_in_file", "existing_seat",
    }  # fmt: skip
    listed = (await owner.get(f"{event}/imports")).json()["items"]
    assert len(listed) == 3
    published = await owner.post(f"{event}/publish", json={"version": 1})
    assert (published.status_code, published.json()["sale_status"]) == (200, "on_sale")


async def test_largest_file_is_accepted(owner, stack_sql):
    """20MB 的檔案經由 Gateway 上傳。內容幾乎都是空白行，因此很快就能執行完。"""
    event = await create_event(owner)
    content = (HEADER + "A,1,1\n").encode()
    content += b"\n" * (MAX_FILE_BYTES - len(content))
    response = await owner.post(f"{event}/imports", files={"file": ("a.csv", content)})
    assert response.status_code == 202, response.text
    request_id = response.headers["X-Request-ID"]
    path = f"{event}/imports/{response.json()['id']}"

    async def status() -> str:
        return (await owner.get(path)).json()["status"]

    await wait_until_equal(status, "succeeded", limit_seconds=30)

    # M13：Gateway 產生的編號由 API 傳到背景工作
    async def services() -> set[str]:
        rows = await stack_sql.fetch(
            """
            SELECT service FROM service_logs
            WHERE request_id = $1 AND event IN ('import_created', 'import_finished')
            """,
            request_id,
        )
        return {row["service"] for row in rows}

    await wait_until_equal(services, {"api", "worker"})
    assert (await owner.get(path)).json()["imported_count"] == 1
