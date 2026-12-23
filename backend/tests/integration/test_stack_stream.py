"""經由 Gateway 的即時連線：轉送、來源檢查、兩個 API 副本與實際執行中的 worker。

斷線重連後畫面是否正確，由前端的 `frontend/src/test/seatStream.test.ts` 以真正的同步邏輯驗證。
"""

import asyncio
import json
from contextlib import AsyncExitStack

import httpx
import pytest
from websockets.exceptions import InvalidStatus

from tests.integration.test_stack_orders import (  # noqa: F401 - 共用 fixture
    GATEWAY_URL,
    open_sale,
    sign_up,
    stack_db,
    stack_sql,
)
from tests.support.api import ALLOWED_ORIGIN, error_code
from tests.support.orders import place_order, seat_ids
from tests.support.streams import open_stream, receive, wait_for_close
from tests.support.waiting import wait_until_equal

pytestmark = pytest.mark.skipif(not GATEWAY_URL, reason="需要 compose.test.yaml 啟動的服務")

SERVER = (GATEWAY_URL or "").replace("http", "ws", 1)


async def test_changes_reach_viewers_on_both_replicas(stack_sql, stack_db, sign_up):  # noqa: F811
    """下單後由執行中的 worker 編號，再由各個 API 副本推送。"""
    buyer = await sign_up()
    event = await open_sale(stack_db, buyer, seats=2)
    [seat, _] = await seat_ids(stack_sql, event)
    async with AsyncExitStack() as streams:
        # Gateway 依序分配，因此數條連線必定包含兩個副本
        connections = [
            await streams.enter_async_context(
                open_stream(SERVER, buyer, event["id"], origin=ALLOWED_ORIGIN)
            )
            for _ in range(6)
        ]
        await place_order(buyer, event, seats=[seat])
        for connection in connections:
            message = await receive(connection, "seats")
            assert (message["from_seq"], message["to_seq"]) == (1, 1)
            assert message["changes"] == [{"seat_id": seat, "status": "held", "version": 2}]
        # 超過一次 heartbeat 的間隔，Gateway 沒有中斷閒置的連線
        assert (await receive(connections[0], "heartbeat"))["seq"] == 1

    async def replicas() -> int:
        return await stack_sql.fetchval(
            """
            SELECT count(DISTINCT instance_id) FROM service_logs
            WHERE event = 'websocket_closed' AND payload->>'path' = $1
            """,
            f"/api/v1/events/{event['id']}/seats/stream",
        )

    await wait_until_equal(replicas, 2)


async def test_browser_can_read_why_the_connection_was_closed(stack_db, sign_up):  # noqa: F811
    """關閉代碼必須完整通過 Gateway。"""
    user = await sign_up()
    event = await open_sale(stack_db, user, seats=1)
    with pytest.raises(InvalidStatus) as rejected:
        async with open_stream(SERVER, user, event["id"], origin="https://evil.example.com"):
            pass
    assert rejected.value.response.status_code == 403
    async with open_stream(SERVER, None, event["id"], origin=ALLOWED_ORIGIN) as connection:
        assert await wait_for_close(connection) == 4401
    async with open_stream(SERVER, user, 999_999_999, origin=ALLOWED_ORIGIN) as connection:
        assert await wait_for_close(connection) == 4404
    async with open_stream(SERVER, user, event["id"], origin=ALLOWED_ORIGIN) as connection:
        await user.client.post("/auth/logout")
        assert await wait_for_close(connection) == 4401


async def test_other_protocols_are_not_forwarded(stack_sql):  # noqa: F811
    """只轉送 WebSocket。其他協定視為一般的請求，否則可能繞過 Gateway 的規則。"""
    async with httpx.AsyncClient(base_url=GATEWAY_URL or "", trust_env=False) as client:
        for path in ("/api/v1/events/1", "/api/v1/events/1/seats/stream"):
            response = await client.get(path, headers={"Upgrade": "h2c", "Connection": "Upgrade"})
            assert "Upgrade" not in response.headers
            assert error_code(response) in ("unauthenticated", "not_found")


async def test_seat_maps_are_compressed_and_confirmed_through_the_gateway(
    stack_db,  # noqa: F811
    sign_up,  # noqa: F811
):
    user = await sign_up()
    event = await open_sale(stack_db, user, seats=4)
    path = f"/events/{event['id']}/seats"
    layout = await user.client.get(f"{path}/layout")
    assert layout.headers["Content-Encoding"] == "gzip"
    assert layout.headers.get_list("Cache-Control") == ["private, no-cache"]
    again = await user.client.get(
        f"{path}/layout", headers={"If-None-Match": layout.headers["ETag"]}
    )
    assert (again.status_code, again.content) == (304, b"")
    status = await user.client.get(f"{path}/status")
    assert status.headers["Content-Encoding"] == "gzip"
    assert status.headers.get_list("Cache-Control") == ["no-store"]
    assert [seat["status"] for seat in status.json()["seats"]] == ["available"] * 4


async def test_many_connections_through_the_gateway(stack_sql, stack_db, sign_up):  # noqa: F811
    """每一條都收到相同的內容。大量連線的結果由壓測情境 B 驗證。"""
    buyer = await sign_up()
    event = await open_sale(stack_db, buyer, seats=4)
    async with AsyncExitStack() as streams:
        connections = await asyncio.gather(
            *(
                streams.enter_async_context(open_stream(SERVER, buyer, event["id"]))
                for _ in range(200)
            )
        )
        await place_order(buyer, event, quantity=4)
        messages = await asyncio.gather(*(receive(item, "seats") for item in connections))
    assert len({json.dumps(message["changes"]) for message in messages}) == 1
