"""多個 API 副本同時檢查同一項異常：只有一筆進行中的告警（M8、M10）。"""

import asyncio
from contextlib import AsyncExitStack
from datetime import timedelta

from tests.support.alerts import add_event, add_orders, read_active, running_checker
from tests.support.metrics import add_orders as add_order_metrics
from tests.support.processes import api_process
from tests.support.waiting import wait_until_equal

REPLICAS = 8
EVENTS = 10


async def test_replicas_share_one_alert(database_url, sql):
    """發生、結束、再次發生，每一步都由所有副本同時檢查。多個對象可發現互相等待的問題。"""
    now = await sql.fetchval("SELECT now()")
    event_ids = [await add_event(sql, seats=1) for _ in range(EVENTS)]
    targets = {("purchase_failure_rate", f"event:{event_id}") for event_id in event_ids}

    async with AsyncExitStack() as stack:
        checkers = [
            await stack.enter_async_context(running_checker(database_url)) for _ in range(REPLICAS)
        ]

        async def check_all(rounds: int = 5) -> None:
            for _ in range(rounds):
                await asyncio.gather(*(checker.check() for checker in checkers))

        await check_all()  # 先建立連線，之後才會真的同時執行
        for occurrence in range(1, 4):
            for event_id in event_ids:
                await add_order_metrics(
                    sql, now + timedelta(seconds=occurrence), event_id=event_id, unavailable=20
                )
            await check_all()
            assert set(await read_active(sql)) == targets
            assert await sql.fetchval("SELECT count(*) FROM alerts") == EVENTS * occurrence

            await sql.execute("TRUNCATE order_metric_seconds")
            await sql.execute(
                "UPDATE alerts SET started_at = started_at - interval '11 seconds',"
                " last_triggered_at = last_triggered_at - interval '11 seconds'"
            )
            await check_all()
            assert await read_active(sql) == {}

    # 開始與結束各由一個副本記錄
    rows = await sql.fetch(
        "SELECT event, count(*) AS count FROM service_logs GROUP BY event ORDER BY event"
    )
    assert {row["event"]: row["count"] for row in rows if row["event"].startswith("alert")} == {
        "alert_started": EVENTS * 3,
        "alert_resolved": EVENTS * 3,
    }
    assert not [row for row in rows if "failed" in row["event"] or "unavailable" in row["event"]]


async def test_real_processes(database_url, sql):
    """兩個真正的 API 程序，沒有 worker。逾時的訂單處理完後，告警自動結束。"""
    settings = {"ALERT_RESOLVE_AFTER_SECONDS": "2"}
    await add_orders(sql, await add_event(sql), 1, "pending_payment", overdue_seconds=60)

    async def checks() -> tuple[int, int]:
        """（告警的筆數，進行中的筆數）。"""
        return tuple(
            await sql.fetchrow(
                "SELECT count(*), count(*) FILTER (WHERE resolved_at IS NULL) FROM alerts"
            )
        )

    with api_process(database_url, **settings), api_process(database_url, **settings):
        for occurrence in (1, 2):
            await sql.execute("UPDATE orders SET status = 'pending_payment'")
            await wait_until_equal(checks, (occurrence, 1))
            await asyncio.sleep(3)
            # 超過結束的時間後，仍是同一筆且持續更新
            assert await checks() == (occurrence, 1)
            await sql.execute("UPDATE orders SET status = 'expired'")
            await wait_until_equal(checks, (occurrence, 0))
