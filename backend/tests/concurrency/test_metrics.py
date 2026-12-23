"""多個 API 程序同時寫入指標：合併後不重複、不遺漏。"""

import asyncio
import signal

import httpx

from tests.support.metrics import Totals, read_order_counts, read_totals
from tests.support.processes import api_process


async def test_two_processes_writing_the_same_seconds(database_url, sql):
    """以真正的兩個程序持續送出請求數秒，停止後的合計必須與送出的數量完全相同。"""
    sent = 0

    async def send(client: httpx.AsyncClient) -> None:
        nonlocal sent
        deadline = asyncio.get_running_loop().time() + 3
        while asyncio.get_running_loop().time() < deadline:
            response = await client.get("/auth/me")
            assert response.status_code == 401
            sent += 1

    with api_process(database_url) as first, api_process(database_url) as second:
        async with (
            httpx.AsyncClient(base_url=first.base_url) as one,
            httpx.AsyncClient(base_url=second.base_url) as other,
        ):
            await asyncio.gather(*(send(client) for client in (one, other) for _ in range(5)))
        # 正常停止時會寫入最後一秒。uvicorn 完成停止的步驟後，會再以收到的訊號結束程序
        assert (first.terminate(), second.terminate()) == (-signal.SIGTERM, -signal.SIGTERM)

    assert sent > 0
    assert await read_totals(sql) == Totals(requests=sent, errors=0, with_latency=sent)
    assert await read_order_counts(sql) == {}
    shared = await sql.fetchval("""
        SELECT count(*) FROM (
            SELECT FROM metric_seconds WHERE request_count > 0 GROUP BY second HAVING count(*) = 2
        ) AS seconds
    """)
    assert shared >= 2, "兩個程序沒有在同一秒寫入，測試沒有意義"
