"""經由真正的 Gateway 匯出，並由 worker-batch 執行（compose.test.yaml 啟動的服務）。"""

import os

import asyncpg
import httpx
import pytest

from tests.support.events import event_request
from tests.support.exports import read_report
from tests.support.waiting import wait_until_equal

GATEWAY_URL = os.environ.get("STACK_GATEWAY_URL")

pytestmark = pytest.mark.skipif(not GATEWAY_URL, reason="需要 compose.test.yaml 啟動的服務")


async def test_report_is_generated_by_the_batch_worker():
    credentials = {"email": "user@example.com", "password": os.environ["TEST_USER_PASSWORD"]}
    async with httpx.AsyncClient(
        base_url=f"{GATEWAY_URL}/api/v1", trust_env=False, timeout=30
    ) as owner:
        assert (await owner.post("/auth/login", json=credentials)).status_code == 200
        created = await owner.post("/events", json=event_request())
        path = f"/events/{created.json()['id']}/exports"
        response = await owner.post(path, json={"timezone": "Asia/Tokyo"})
        assert response.status_code == 202, response.text
        request_id = response.headers["X-Request-ID"]
        job_path = f"{path}/{response.json()['id']}"

        async def status() -> str:
            return (await owner.get(job_path)).json()["status"]

        await wait_until_equal(status, "succeeded")
        file = await owner.get(f"{job_path}/file")
        assert file.status_code == 200
        assert file.headers["Content-Disposition"].endswith('.xlsx"')
        report = read_report(file.content)
        assert report.summary["時區"] == "Asia/Tokyo"
        assert set(report.zones) == {"A", "B"}

        assert (await owner.delete(job_path)).status_code == 204
        assert (await owner.get(job_path)).status_code == 404

    # M13：Gateway 產生的編號由 API 傳到背景工作
    connection = await asyncpg.connect(os.environ["STACK_DATABASE_URL"])
    try:

        async def services() -> set[str]:
            rows = await connection.fetch(
                """
                SELECT service FROM service_logs
                WHERE request_id = $1 AND event IN ('export_created', 'export_finished')
                """,
                request_id,
            )
            return {row["service"] for row in rows}

        await wait_until_equal(services, {"api", "worker"})
    finally:
        await connection.close()
