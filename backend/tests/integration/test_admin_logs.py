"""以請求編號查詢日誌：比對的欄位、順序與分頁。"""

from datetime import UTC, datetime, timedelta

import pytest

from app.modules.auth.roles import Role
from tests.support.accounts import sign_in
from tests.support.api import error_code
from tests.support.waiting import wait_until_equal

START = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
async def admin(api):
    return (await sign_in(api, Role.ADMIN)).client


async def add_log(
    sql, event: str, seconds: float, request_id: str | None, parent: str | None = None
) -> None:
    await sql.execute(
        """
        INSERT INTO service_logs (logged_at, service, instance_id, request_id, parent_request_id,
                                  level, event, payload)
        VALUES ($1, 'payment', 'x', $2, $3, 'warning', $4, '{"金額": [100]}')
        """,
        START + timedelta(seconds=seconds),
        request_id,
        parent,
        event,
    )


async def test_logs_of_the_request_and_the_requests_it_caused(admin, sql):
    """依時間排序，不依寫入的順序：各服務批次寫入，較早的日誌可能較晚寫入。"""
    await add_log(sql, "callback", 3, "req-callback", "req-1")
    await add_log(sql, "payment", 1, "req-1")
    await add_log(sql, "worker", 2, "req-1")
    await add_log(sql, "other", 2, "req-10")
    await add_log(sql, "background", 2, None)
    response = await admin.get("/admin/logs?request_id=req-1")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["event"] for item in body["items"]] == ["payment", "worker", "callback"]
    assert body["next_cursor"] is None
    assert body["items"][-1] == {
        "logged_at": "2026-01-01T00:00:03Z",
        "service": "payment",
        "instance_id": "x",
        "request_id": "req-callback",
        "parent_request_id": "req-1",
        "level": "warning",
        "event": "callback",
        "payload": {"金額": [100]},
    }
    # 以回呼自己的編號查詢時，只列出回呼
    items = (await admin.get("/admin/logs?request_id=req-callback")).json()["items"]
    assert [item["event"] for item in items] == ["callback"]


async def test_no_result(admin):
    response = await admin.get("/admin/logs?request_id=unknown")
    assert response.json() == {"items": [], "next_cursor": None}


async def test_pages(admin, sql):
    """相同時間的日誌也不可重複或遺漏。"""
    for number in range(5):
        await add_log(sql, f"event-{number}", number // 3, "req-1")
    events, query = [], "request_id=req-1&limit=2"
    for _ in range(3):
        body = (await admin.get(f"/admin/logs?{query}")).json()
        events += [item["event"] for item in body["items"]]
        query = f"request_id=req-1&limit=2&cursor={body['next_cursor']}"
    assert body["next_cursor"] is None
    assert events == [f"event-{number}" for number in range(5)]


async def test_real_request_can_be_found_by_its_response_header(admin):
    """錯誤畫面顯示的編號，稍後就能查到對應的存取日誌。"""
    failed = await admin.get("/events/999")
    request_id = failed.json()["error"]["request_id"]

    async def statuses() -> list[int]:
        # 從錯誤訊息複製時可能多了空白
        body = (await admin.get("/admin/logs", params={"request_id": f" {request_id} "})).json()
        return [item["payload"]["status_code"] for item in body["items"]]

    await wait_until_equal(statuses, [404])


@pytest.mark.parametrize(
    "query",
    [
        "",
        "request_id=",
        "request_id=a%00",
        "request_id=a_b",
        f"request_id={'a' * 65}",
        "request_id=a&cursor=x",
    ],
)
async def test_invalid_query(admin, query):
    response = await admin.get(f"/admin/logs?{query}")
    assert (response.status_code, error_code(response)) == (422, "validation_failed")
